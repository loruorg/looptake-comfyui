"""A Looptake API in memory, with the answers of the real one, so that the tests cost nothing.

`python fake_looptake.py PORT` serves it for tests/run_comfyui.py. A run with the prompt "slow" never ends, and one with
the prompt "refused" fails.
"""

import io
import sys
import uuid
from typing import Any

from aiohttp import web

KEY = "lt_live_test"


def model(id: str, kind: str, rates: dict[str, float], **more: Any) -> dict[str, Any]:
    lists = {"inputs": ["text"], "aspectRatios": [], "durations": [], "maxReferences": 0, "params": ["prompt"], "tags": []}
    return {"id": id, "kind": kind, **lists, "price": {"unit": "each", "rates": rates}, "available": True, **more}


MODELS = [
    model(
        "lab/image-a",
        "image",
        {"1K": 0.04, "2K": 0.08},
        inputs=["text", "reference"],
        aspectRatios=["1:1", "16:9"],
        maxReferences=2,
        maxImages=4,
        params=["prompt", "seed"],
    ),
    model("lab/image-b", "image", {"low": 0.01, "high": 0.2}, aspectRatios=["1:1"]),
    model("lab/image-svg", "image", {"*": 0.001}, tags=["vector"]),
    model(
        "lab/video-a",
        "video",
        {"480p": 0.05, "720p": 0.1},
        inputs=["text", "first_frame", "last_frame"],
        aspectRatios=["16:9", "9:16"],
        durations=[2, 4],
    ),
    model("lab/video-b", "video", {"480p": 0.02}, inputs=["text", "first_frame"], aspectRatios=["16:9"], durations=[1, 2]),
    model("lab/speech-a", "speech", {"*": 0.01}, voices=["ann", "bob"]),
    model("lab/music-a", "music", {"*": 0.04}),
]


class FakeLooptake:
    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self.run_keys: list[str | None] = []
        self.files: dict[str, bytes] = {}
        self.upload_headers: list[dict[str, str]] = []
        # Statuses for the next requests that start a run, before the API answers as usual.
        self.trouble: list[web.Response] = []
        self.error: str | None = None
        self.polls = 1
        self._left: dict[str, int] = {}

    def app(self) -> web.Application:
        app = web.Application(client_max_size=2**28)
        api = "/api/v1"
        app.add_routes(
            [
                web.get(f"{api}/models", self._models),
                web.post(f"{api}/lab/runs", self._start),
                web.get(f"{api}/lab/runs/{{id}}", self._run),
                web.post(f"{api}/uploads", self._slot),
                web.put("/storage/{id}", self._store),
                web.post(f"{api}/uploads/{{id}}/complete", self._complete),
                web.get("/media/{name}", self._media),
                web.route("*", "/away", self._away),
                web.get("/loop", self._loop),
                web.get("/files/{id}", self._file),
            ]
        )
        return app

    async def _models(self, request: web.Request) -> web.Response:
        assert request.query["available"] == "true"
        assert "Authorization" not in request.headers
        return data({"models": [entry for entry in MODELS if entry["kind"] == request.query["kind"]]})

    async def _start(self, request: web.Request) -> web.Response:
        self.run_keys.append(request.headers.get("Idempotency-Key"))
        if self.trouble:
            return self.trouble.pop(0)
        if request.headers.get("Authorization") != f"Bearer {KEY}":
            return refuse(401, "unauthorized", "The API key is not valid.")
        self.runs.append(await request.json())
        id = f"run_{len(self.runs)}"
        self._left[id] = 10**6 if self.runs[-1]["prompt"] == "slow" else self.polls
        return data(self._state(request, id), 202)

    async def _run(self, request: web.Request) -> web.Response:
        id = request.match_info["id"]
        self._left[id] -= 1
        return data(self._state(request, id))

    def _state(self, request: web.Request, id: str) -> dict[str, Any]:
        body = self.runs[int(id.removeprefix("run_")) - 1]
        ready = self._left[id] <= 0
        error = self.error or ("The provider refused the prompt." if body["prompt"] == "refused" else None)
        status = "running" if not ready else "failed" if error else "succeeded"
        kind = "audio" if body["kind"] in ("speech", "music") else body["kind"]
        output = {"url": f"{origin(request)}/media/{kind}", "kind": kind}
        outputs = [output] * body.get("count", 1) if status == "succeeded" else []
        item = {"model": body["models"][0], "status": status, "outputs": outputs, "error": error if ready else None}
        return {"id": id, "status": status, "items": [item]}

    async def _slot(self, request: web.Request) -> web.Response:
        body = await request.json()
        id = f"asset_{uuid.uuid4().hex}"
        headers = {"Content-Type": body["contentType"], "Cache-Control": "public, max-age=86400"}
        return data(
            {"assetId": id, "uploadUrl": f"{origin(request)}/storage/{id}?signature=x", "method": "PUT", "headers": headers}, 201
        )

    async def _store(self, request: web.Request) -> web.Response:
        self.upload_headers.append(dict(request.headers))
        self.files[request.match_info["id"]] = await request.read()
        return web.Response()

    async def _file(self, request: web.Request) -> web.Response:
        return web.Response(body=self.files[request.match_info["id"]])

    async def _complete(self, request: web.Request) -> web.Response:
        id = request.match_info["id"]
        return data({"id": id, "url": f"{origin(request)}/files/{id}", "name": (await request.json())["name"]}, 201)

    async def _away(self, request: web.Request) -> web.Response:
        assert "Authorization" not in request.headers or request.method == "POST"
        raise web.HTTPFound("/media/image")

    async def _loop(self, request: web.Request) -> web.Response:
        raise web.HTTPFound("/loop")

    async def _media(self, request: web.Request) -> web.Response:
        return web.Response(body=media(request.match_info["name"]))


def origin(request: web.Request) -> str:
    return f"{request.scheme}://{request.host}"


def data(value: Any, status: int = 200) -> web.Response:
    return web.json_response({"success": True, "data": value}, status=status)


def refuse(status: int, type: str, message: str, **headers: str) -> web.Response:
    return web.json_response({"success": False, "error": {"type": type, "message": message}}, status=status, headers=headers)


def media(kind: str) -> bytes:
    import av
    import numpy as np
    from PIL import Image

    buffer = io.BytesIO()
    if kind == "image":
        Image.new("RGB", (160, 90), (200, 40, 40)).save(buffer, "PNG")
        return buffer.getvalue()
    with av.open(buffer, "w", format="mp4" if kind == "video" else "mp3") as file:
        if kind == "video":
            stream = file.add_stream("h264", rate=8)
            stream.width, stream.height, stream.pix_fmt = 160, 96, "yuv420p"
            frames = [av.VideoFrame.from_ndarray(np.full((96, 160, 3), shade, np.uint8), "rgb24") for shade in range(0, 160, 10)]
        else:
            stream = file.add_stream("mp3", rate=44100, layout="mono")
            tone = np.sin(np.arange(1152 * 20) / 20).astype(np.float32).reshape(20, 1, 1152)
            frames = [av.AudioFrame.from_ndarray(part, "fltp", "mono") for part in tone]
            for frame in frames:
                frame.sample_rate = 44100
        for frame in [*frames, None]:
            file.mux(stream.encode(frame))
    return buffer.getvalue()


if __name__ == "__main__":
    web.run_app(FakeLooptake().app(), host="127.0.0.1", port=int(sys.argv[1]), print=None)
