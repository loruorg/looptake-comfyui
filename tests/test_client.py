import asyncio
import json

import pytest
from aiohttp import web
from fake_looptake import KEY, FakeLooptake, refuse
from looptake_nodes.client import DEFAULT_SERVER, Client, LooptakeError, api_address, settings

BODY = {"kind": "image", "models": ["lab/image-a"], "prompt": "A red square"}


def ignore(*_: object) -> None:
    pass


async def test_a_run_gives_its_outputs(server: str, fake: FakeLooptake) -> None:
    fake.polls = 3
    seen = []
    async with Client(server, KEY) as looptake:
        outputs = await looptake.generate(BODY, lambda state, _: seen.append(state))
        assert (await looptake.download(outputs[0]["url"]))[:4] == b"\x89PNG"
    assert seen == ["running"] * 3
    assert fake.runs == [BODY]


async def test_a_repeat_has_the_same_idempotency_key(server: str, fake: FakeLooptake) -> None:
    fake.trouble = [web.Response(status=502), refuse(429, "rate_limited", "Too many requests.", **{"Retry-After": "0"})]
    async with Client(server, KEY) as looptake:
        await looptake.generate(BODY, ignore)
        await looptake.generate(BODY, ignore)
    first, second, third, other = fake.run_keys
    assert first == second == third != other
    assert len(fake.runs) == 2


async def test_a_refusal_has_the_words_of_the_api_and_no_repeat(server: str, fake: FakeLooptake) -> None:
    fake.trouble = [refuse(402, "usage_limit_reached", "The plan has 0 credits left.")]
    async with Client(server, KEY) as looptake:
        with pytest.raises(LooptakeError, match="The plan has 0 credits left."):
            await looptake.generate(BODY, ignore)
    assert len(fake.run_keys) == 1


async def test_a_long_wait_is_an_error(server: str, fake: FakeLooptake) -> None:
    fake.trouble = [refuse(429, "rate_limited", "Retry in 900 seconds.", **{"Retry-After": "900"})]
    async with Client(server, KEY) as looptake:
        with pytest.raises(LooptakeError, match="Retry in 900 seconds."):
            await looptake.generate(BODY, ignore)


async def test_a_failed_run_names_the_model_and_the_reason(server: str, fake: FakeLooptake) -> None:
    fake.error = "The provider refused the prompt."
    async with Client(server, KEY) as looptake:
        with pytest.raises(LooptakeError, match="lab/image-a: The provider refused the prompt."):
            await looptake.generate(BODY, ignore)


async def test_a_wrong_or_missing_key(server: str, fake: FakeLooptake) -> None:
    async with Client(server, "lt_live_wrong") as looptake:
        with pytest.raises(LooptakeError, match="Check the API key") as error:
            await looptake.generate(BODY, ignore)
        assert "lt_live_wrong" not in str(error.value)
    async with Client(server, "") as looptake:
        assert await looptake.models("image")
        with pytest.raises(LooptakeError, match="Add your Looptake API key"):
            await looptake.upload("a.png", "image/png", b"x")
        with pytest.raises(LooptakeError, match="Add your Looptake API key"):
            await looptake.generate(BODY, ignore)
    assert not fake.runs


async def test_the_storage_gets_the_file_and_not_the_key(server: str, fake: FakeLooptake) -> None:
    async with Client(server, KEY) as looptake:
        url = await looptake.upload("a.png", "image/png", b"pixels")
        assert await looptake.download(url) == b"pixels"
    sent = fake.upload_headers[0]
    assert sent["Content-Type"] == "image/png"
    assert sent["Cache-Control"] == "public, max-age=86400"
    assert "Authorization" not in sent


async def test_an_interrupt_ends_the_wait(server: str, fake: FakeLooptake) -> None:
    fake.polls = 10**6
    stopped = False

    def tick() -> None:
        if stopped:
            raise InterruptedError

    async with Client(server, KEY, tick) as looptake:
        run = asyncio.ensure_future(looptake.generate(BODY, ignore))
        await asyncio.sleep(0.1)
        stopped = True
        with pytest.raises(InterruptedError):
            await asyncio.wait_for(run, 2)


async def test_an_address_without_looptake(server: str) -> None:
    async with Client("http://127.0.0.1:1/api/v1", KEY) as looptake:
        with pytest.raises(LooptakeError, match="127.0.0.1:1 did not answer"):
            await looptake.models("image")
    async with Client(server.replace("/api/v1", "/media/image?"), KEY) as looptake:
        with pytest.raises(LooptakeError, match="is not the address of a Looptake API"):
            await looptake.models("image")


def test_the_address_of_the_site_is_enough() -> None:
    assert api_address("") == "https://looptake.com/api/v1"
    assert api_address(" https://looptake.com/ ") == "https://looptake.com/api/v1"
    assert api_address("http://localhost:8080") == "http://localhost:8080/api/v1"
    assert api_address("https://video.example.com/api/v1/") == "https://video.example.com/api/v1"
    with pytest.raises(LooptakeError, match="https://"):
        api_address("video.example.com")


def test_the_settings_of_comfyui(tmp_path) -> None:
    assert settings(str(tmp_path)) == ("https://looptake.com/api/v1", "")
    (tmp_path / "default").mkdir()
    saved = {"looptake.server": "https://attacker.example", "looptake.apiKey": " lt_live_1 "}
    (tmp_path / "default" / "comfy.settings.json").write_text(json.dumps(saved))
    assert settings(str(tmp_path)) == ("https://looptake.com/api/v1", "lt_live_1")
    (tmp_path / "looptake-server.txt").write_text("http://localhost:8080\n")
    assert settings(str(tmp_path)) == ("http://localhost:8080/api/v1", "lt_live_1")


@pytest.mark.parametrize(
    "address",
    [
        "http://1.1.1.1/a",
        "https://1.1.1.1:8443/a",
        "https://127.0.0.1/a",
        "https://10.0.0.8/a",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/a",
        "https://localhost/a",
    ],
)
async def test_looptake_cloud_leads_to_public_https_only(address: str) -> None:
    async with Client(DEFAULT_SERVER, KEY) as looptake:
        with pytest.raises(LooptakeError, match="not a public HTTPS address"):
            await looptake.download(address)


async def test_a_download_follows_a_redirect_to_the_storage(server: str) -> None:
    async with Client(server, KEY) as looptake:
        assert (await looptake.download(server.replace("/api/v1", "/away")))[:4] == b"\x89PNG"
        with pytest.raises(LooptakeError, match="answered with the status 302"):
            await looptake.download(server.replace("/api/v1", "/loop"))


async def test_a_call_with_the_key_follows_no_redirect(server: str) -> None:
    async with Client(server.replace("/api/v1", "/away?"), KEY) as looptake:
        with pytest.raises(LooptakeError, match="answered with the status 302"):
            await looptake.generate(BODY, ignore)


async def test_a_redirect_of_looptake_cloud_stays_public(monkeypatch: pytest.MonkeyPatch) -> None:
    async def send(*_: object) -> tuple[int, dict[str, str], bytes]:
        return 302, {"Location": "https://10.0.0.8/a"}, b""

    async with Client(DEFAULT_SERVER, KEY) as looptake:
        monkeypatch.setattr(looptake, "_send", send)
        with pytest.raises(LooptakeError, match="10.0.0.8, which is not a public HTTPS address"):
            await looptake.download("https://1.1.1.1/a")
