"""Runs workflows with the nodes in a real ComfyUI.

run_comfyui.py URL          against tests/fake_looptake.py, at no cost (see comfyui.sh)
run_comfyui.py URL --real   against the Looptake server in the settings of that ComfyUI. It makes one image, one
                            video of 1 to 4 seconds and one spoken sentence, for some cents.
"""

import json
import sys
import time
import urllib.request
from typing import Any

URL = sys.argv[1]
REAL = "--real" in sys.argv
IMAGE = {"model": "auto (cheapest)", "aspect_ratio": "auto", "resolution": "cheapest", "count": 1, "seed": 7}
VIDEO = {"model": "auto (cheapest)", "seconds": 2, "aspect_ratio": "auto", "resolution": "cheapest", "sound": False, "seed": 7}
PICTURE = {"class_type": "EmptyImage", "inputs": {"width": 320, "height": 180, "batch_size": 2, "color": 16711680}}


def call(path: str, body: dict[str, Any] | None = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(
        urllib.request.Request(URL + path, data, {"Content-Type": "application/json"}), timeout=30
    ) as answer:
        text = answer.read()
    return json.loads(text) if text else None


def queue(**nodes: dict[str, Any]) -> str:
    return call("/prompt", {"prompt": nodes})["prompt_id"]


def finish(prompt_id: str, limit: int = 600) -> tuple[dict[str, Any], str]:
    """The outputs of the nodes, and the error of the workflow."""
    for _ in range(limit * 4):
        done = call(f"/history/{prompt_id}").get(prompt_id)
        if done and done["status"]["status_str"] in ("success", "error"):
            messages = done["status"]["messages"]
            errors = [
                m[1].get("exception_message", m[0]) for m in messages if m[0] in ("execution_error", "execution_interrupted")
            ]
            return done["outputs"], "".join(errors)
        time.sleep(0.25)
    raise AssertionError("the workflow did not end")


def run(**nodes: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return finish(queue(**nodes))


def image(prompt: str = "A red square", **inputs: Any) -> dict[str, Any]:
    return {"class_type": "LooptakeGenerateImage", "inputs": {**IMAGE, "prompt": prompt, **inputs}}


def video(prompt: str = "The square turns", **inputs: Any) -> dict[str, Any]:
    return {"class_type": "LooptakeGenerateVideo", "inputs": {**VIDEO, "prompt": prompt, **inputs}}


def audio(prompt: str = "Hello from ComfyUI.", **inputs: Any) -> dict[str, Any]:
    model = {"model": "auto (cheapest)", "voice": "", "seed": 7}
    return {"class_type": "LooptakeGenerateAudio", "inputs": {**model, "prompt": prompt, **inputs}}


def show(kind: str, source: str) -> dict[str, Any]:
    return {
        "image": {"class_type": "PreviewImage", "inputs": {"images": [source, 0]}},
        "video": {
            "class_type": "SaveVideo",
            "inputs": {"video": [source, 0], "filename_prefix": "looptake", "format": "auto", "codec": "auto"},
        },
        "audio": {"class_type": "PreviewAudio", "inputs": {"audio": [source, 0]}},
    }[kind]


def save(**inputs: Any) -> dict[str, Any]:
    return {"class_type": "LooptakeSave", "inputs": {"name": "ComfyUI test", **inputs}}


def check(name: str, value: object, error: str = "") -> None:
    assert value, f"{name} {error}"
    print("ok:", name, flush=True)


def test_real() -> None:
    models = call("/looptake/models?kind=video")
    check(f"{len(models) - 1} video models", len(models) > 1)
    started = time.monotonic()
    out, error = run(
        still=image("A small red paper boat on a calm lake at sunrise, wide shot", aspect_ratio="16:9"),
        clip=video("The boat drifts slowly to the right. The camera stays still.", first_frame=["still", 0]),
        voice=audio(),
        seen=show("image", "still"),
        played=show("video", "clip"),
        heard=show("audio", "voice"),
        kept=save(images=["still", 0], video=["clip", 0]),
    )
    check(f"image, image to video, speech and two uploads in {time.monotonic() - started:.0f} s", not error, error)
    check("the previews", all(out.get(name) for name in ("seen", "played", "heard")))
    check("the addresses of the saved files", len(out["kept"]["text"]) == 2)
    print(json.dumps({name: out[name] for name in ("seen", "played", "heard")}))
    _, error = run(still=image("A lake", model="lab/gone"), seen=show("image", "still"))
    check("an unknown model is refused", "cannot run lab/gone now" in error, error)


def test_fake() -> None:
    info = call("/object_info")
    names = {name for name in info if name.startswith("Looptake")}
    check("the four nodes", len(names) == 4)
    check("the models of the server", call("/looptake/models?kind=image") == ["auto (cheapest)", "lab/image-a", "lab/image-b"])

    out, error = run(still=image(count=3, model="lab/image-a"), seen=show("image", "still"))
    check("a batch of images", len(out["seen"]["images"]) == 3, error)
    out, error = run(picture=PICTURE, still=image(references=["picture", 0]), seen=show("image", "still"))
    check("an image from two references", out.get("seen"), error)
    out, error = run(
        picture=PICTURE, clip=video(first_frame=["picture", 0], last_frame=["picture", 0]), played=show("video", "clip")
    )
    check("a video between two frames", out.get("played"), error)
    out, error = run(voice=audio(voice="bob"), heard=show("audio", "voice"))
    check("speech", out.get("heard"), error)
    out, error = run(song=audio("Slow piano", model="lab/music-a"), heard=show("audio", "song"))
    check("music", out.get("heard"), error)
    out, error = run(picture=PICTURE, clip=video(), kept=save(images=["picture", 0], video=["clip", 0]))
    check("two images and a video in the library", len(out["kept"]["text"]) == 3, error)
    for address in out["kept"]["text"]:
        with urllib.request.urlopen(address, timeout=10) as answer:
            check("no workflow in the saved file", b"class_type" not in answer.read())

    for name, node, words in [
        ("a refused prompt", image("refused"), "The provider refused the prompt."),
        ("an unknown ratio", image(model="lab/image-a", aspect_ratio="4:5"), "does not make 4:5"),
        ("an unknown voice", audio(voice="eve"), "It has ann, bob."),
        ("an empty prompt", image(" "), "Write a prompt."),
    ]:
        kind = "audio" if node["class_type"] == "LooptakeGenerateAudio" else "image"
        _, error = run(node=node, end=show(kind, "node"))
        check(name, words in error, error)

    started = time.monotonic()
    slow = queue(a=image("slow"), b=video("slow"), seen=show("image", "a"), played=show("video", "b"))
    time.sleep(3)
    call("/interrupt", {})
    _, error = finish(slow, 5)
    check(f"an interrupt ends two runs after {time.monotonic() - started:.0f} s", error == "execution_interrupted", error)
    out, error = run(still=image(seed=8), seen=show("image", "still"))
    check("the next workflow runs", out.get("seen"), error)


if REAL:
    test_real()
else:
    test_fake()
