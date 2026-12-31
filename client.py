"""The Looptake REST API: https://looptake.com/developers/docs."""

import asyncio
import ipaddress
import json
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urljoin, urlsplit

import aiohttp
from typing_extensions import Self

DEFAULT_SERVER = "https://looptake.com/api/v1"
SERVER_FILE = "looptake-server.txt"
KEY_SETTING = "looptake.apiKey"
ATTEMPTS = 3
REDIRECTS = 3
FIRST_PAUSE_SECONDS = 1.0
# A longer wait than this is an error that the user reads, not a pause.
LONGEST_PAUSE_SECONDS = 120.0
TICK_SECONDS = 0.5
FIRST_POLL_SECONDS = 2.0
LONGEST_POLL_SECONDS = 10.0
RUN_DEADLINE_SECONDS = 3600
# Proxy apps answer each DNS question with an address of this range.
PROXY_ADDRESSES = ipaddress.ip_network("198.18.0.0/15")
TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)

T = TypeVar("T")


class LooptakeError(Exception):
    """A text for the person who runs the workflow. It never has the API key."""


def settings(user_folder: str) -> tuple[str, str]:
    """The address of the API and the key. They are never in a workflow.

    Everyone who can open ComfyUI can change its settings. So the address is in a file that the web server of ComfyUI does
    not write, and nobody can send the key to another server from the browser.
    """
    folder = Path(user_folder)
    try:
        server = (folder / SERVER_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        server = ""
    try:
        saved = json.loads((folder / "default" / "comfy.settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return api_address(server), (saved.get(KEY_SETTING) or "").strip()


def api_address(server: str) -> str:
    """The address of the API, also when the user gives the address of the site."""
    server = server.strip().rstrip("/") or DEFAULT_SERVER
    parts = urlsplit(server)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise LooptakeError(f"The address in {SERVER_FILE} must start with https:// or http://.")
    return server if parts.path else f"{server}/api/v1"


class Client:
    def __init__(self, server: str, key: str, tick: Callable[[], None] = lambda: None):
        """`tick` runs while the client waits. It raises when ComfyUI stops the workflow."""
        self._server = server
        # The owner of the ComfyUI machine named this server, so its storage can be in the same private network.
        self._own_server = server != DEFAULT_SERVER
        self._key = key
        self._tick = tick

    async def __aenter__(self) -> Self:
        self._session = aiohttp.ClientSession(timeout=TIMEOUT, trust_env=True)
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._session.close()

    async def models(self, kind: str) -> list[dict[str, Any]]:
        """The models of this kind that the server can run now."""
        return (await self._call("GET", f"/models?kind={kind}&available=true", with_key=False))["models"]

    async def upload(self, name: str, content_type: str, data: bytes) -> str:
        """Puts a file in the asset library and gives its URL."""
        self._need_key()
        slot = await self._call("POST", "/uploads", {"filename": name, "contentType": content_type, "bytes": len(data)})
        # The storage has its own signature in the address, so it does not get the API key.
        await self._request(slot["method"], slot["uploadUrl"], slot["headers"], data)
        asset = await self._call("POST", f"/uploads/{slot['assetId']}/complete", {"name": name})
        return asset["url"]

    async def generate(self, body: dict[str, Any], report: Callable[[str, float], None]) -> list[dict[str, Any]]:
        """Starts a run on one model, waits for it and gives its outputs. `report` gets the state and the seconds."""
        self._need_key()
        run = await self._call("POST", "/lab/runs", body)
        started, pause = time.monotonic(), FIRST_POLL_SECONDS
        while run["status"] not in ("succeeded", "failed"):
            waited = time.monotonic() - started
            if waited > RUN_DEADLINE_SECONDS:
                raise LooptakeError(f"The run {run['id']} is not ready after an hour. Look for its result in Looptake.")
            report(run["status"], waited)
            await self._watch(asyncio.sleep(pause))
            pause = min(pause * 1.5, LONGEST_POLL_SECONDS)
            run = await self._call("GET", f"/lab/runs/{run['id']}")
        item = run["items"][0]
        if item["status"] == "failed" or not item["outputs"]:
            raise LooptakeError(f"{item['model']}: {item.get('error') or 'the generation failed without a reason.'}")
        return item["outputs"]

    async def download(self, url: str) -> bytes:
        """The bytes of a result. A server without a CDN answers with a redirect to its storage."""
        return await self._request("GET", url, {}, redirects=REDIRECTS)

    def _need_key(self) -> None:
        if not self._key:
            raise LooptakeError(
                "Add your Looptake API key under Settings, Looptake. You make one in Looptake under Settings, Developers."
            )

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None, with_key: bool = True) -> Any:
        headers = {"Accept": "application/json"}
        if with_key:
            headers["Authorization"] = f"Bearer {self._key}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            # The key is the same for each attempt, so a repeat never starts or charges a second run.
            headers |= {"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())}
        answer = await self._request(method, self._server + path, headers, data)
        try:
            return json.loads(answer)["data"]
        except (ValueError, KeyError, TypeError):
            raise LooptakeError(
                f"{self._server} is not the address of a Looptake API. Check the address in {SERVER_FILE}."
            ) from None

    async def _request(
        self, method: str, url: str, headers: dict[str, str], data: bytes | None = None, redirects: int = 0
    ) -> bytes:
        """The body of the answer. Tries again when the server is busy or does not answer."""
        host = urlsplit(url).netloc
        for attempt in range(1, ATTEMPTS + 1):
            pause = FIRST_PAUSE_SECONDS * 2 ** (attempt - 1)
            try:
                await self._watch(self._check_address(url))
                status, answer, body = await self._watch(self._send(method, url, headers, data))
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt == ATTEMPTS:
                    raise LooptakeError(f"{host} did not answer ({type(error).__name__}). Try again later.") from None
            else:
                if 200 <= status < 300:
                    return body
                if status in (301, 302, 303, 307, 308) and redirects and "Location" in answer:
                    return await self._request(method, urljoin(url, answer["Location"]), headers, data, redirects - 1)
                wait = answer.get("Retry-After", "")
                pause = max(pause, float(wait) if wait.isdigit() else 0.0)
                busy = status == 429 or status >= 500
                if not busy or attempt == ATTEMPTS or pause > LONGEST_PAUSE_SECONDS:
                    raise LooptakeError(refusal(host, status, body))
            await self._watch(asyncio.sleep(pause))
        raise AssertionError("each attempt returns, raises or repeats")

    async def _check_address(self, url: str) -> None:
        """Looptake Cloud gives the addresses of uploads and results. They must never lead into the user's network."""
        if self._own_server:
            return
        parts = urlsplit(url)
        try:
            found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            # Behind a proxy only the proxy knows the name. Without one, the request fails with a clear error.
            found = []
        addresses = [ipaddress.ip_address(entry[4][0]) for entry in found]
        public = all(address.is_global or address in PROXY_ADDRESSES for address in addresses)
        if parts.scheme != "https" or parts.port not in (None, 443) or not public:
            raise LooptakeError(f"Looptake gave the address {parts.netloc}, which is not a public HTTPS address.")

    async def _send(
        self, method: str, url: str, headers: dict[str, str], data: bytes | None
    ) -> tuple[int, Mapping[str, str], bytes]:
        async with self._session.request(method, url, headers=headers, data=data, allow_redirects=False) as answer:
            return answer.status, answer.headers, await answer.read()

    async def _watch(self, work: Awaitable[T]) -> T:
        """Waits for `work`, and drops it when `tick` raises."""
        task = asyncio.ensure_future(work)
        try:
            while not task.done():
                self._tick()
                await asyncio.wait({task}, timeout=TICK_SECONDS)
            return task.result()
        finally:
            task.cancel()


def refusal(host: str, status: int, body: bytes) -> str:
    """The words of the API, or the status when the answer is not from the API."""
    try:
        words = json.loads(body)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return f"{host} answered with the status {status}."
    return f"{words} Check the API key under Settings, Looptake." if status == 401 else words
