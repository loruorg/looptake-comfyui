import asyncio
import contextvars
import io
import logging
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import av
import folder_paths
import numpy as np
import torch
from aiohttp import web
from comfy.model_management import InterruptProcessingException, processing_interrupted
from comfy.utils import ProgressBar
from comfy_api.latest import InputImpl
from PIL import Image, UnidentifiedImageError
from server import PromptServer

from .client import Client, LooptakeError, settings
from .models import AUTO, CHEAPEST, DEFAULT, RATIO_AUTO, choose, nearest_ratio, usable

log = logging.getLogger("looptake")

KINDS = ("image", "video", "speech", "music")
RATIOS = [RATIO_AUTO, "1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "4:5", "5:4", "21:9", "2:1", "1:2"]
VIDEO_RESOLUTIONS = [DEFAULT, CHEAPEST, "480p", "720p", "768p", "1080p", "2K", "4K"]
IMAGE_RESOLUTIONS = [DEFAULT, CHEAPEST, "512", "768", "1K", "1.5K", "2K", "4K", "low", "medium", "high"]


def stop_when_interrupted() -> None:
    if processing_interrupted():
        raise InterruptProcessingException()


def connect() -> Client:
    return Client(*settings(folder_paths.get_user_directory()), stop_when_interrupted)


@PromptServer.instance.routes.get("/looptake/models")
async def list_models(request: web.Request) -> web.Response:
    """The options of the `model` inputs, from the user's own server."""
    kinds = [kind for kind in request.query.get("kind", "").split(",") if kind in KINDS]
    try:
        async with Client(*settings(folder_paths.get_user_directory())) as looptake:
            models = [model for kind in kinds for model in usable(await looptake.models(kind))]
    except LooptakeError as error:
        log.warning("Looptake: %s", error)
        models = []
    return web.json_response([AUTO, *(model["id"] for model in models)])


def model_input(kind: str, tooltip: str) -> tuple[str, dict[str, Any]]:
    return (
        "COMBO",
        {
            "default": AUTO,
            "options": [AUTO],
            "remote": {"route": f"/looptake/models?kind={kind}", "refresh_button": True},
            "tooltip": tooltip,
        },
    )


def text_input(tooltip: str, default: str = "", multiline: bool = False) -> tuple[str, dict[str, Any]]:
    return ("STRING", {"default": default, "multiline": multiline, "tooltip": tooltip})


def choice(options: list[str], tooltip: str) -> tuple[list[str], dict[str, Any]]:
    return (options, {"default": options[0], "tooltip": tooltip})


SEED = (
    "INT",
    {
        "default": 0,
        "min": 0,
        "max": 2**31 - 1,
        "control_after_generate": "fixed",
        "tooltip": "Change it to get another result. Models that take no seed make another result too.",
    },
)
MODEL_TOOLTIP = "The models that your Looptake server can run now. auto takes the cheapest one that fits the other inputs."


class Node:
    CATEGORY = "Looptake"
    FUNCTION = "run"

    def run(self, **inputs: Any) -> Any:
        # ComfyUI does not pass an interrupt on to a node that awaits, so the node blocks and awaits in its own thread.
        context = contextvars.copy_context()
        with ThreadPoolExecutor(1) as thread:
            return thread.submit(context.run, asyncio.run, self.work(**inputs)).result()

    async def work(self, **inputs: Any) -> Any:
        raise NotImplementedError


class ModelNode(Node):
    @classmethod
    def VALIDATE_INPUTS(cls, model: str) -> bool | str:
        # The options come from the server, so ComfyUI has no list to compare with.
        return bool(model) or "Choose a model."


class GenerateImage(ModelNode):
    DESCRIPTION = "Makes images from a prompt, and from reference images, with the image models of your Looptake server."
    RETURN_TYPES = ("IMAGE",)

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "prompt": text_input("What the image shows. With references, call them A, B, C in their order.", multiline=True),
                "model": model_input("image", MODEL_TOOLTIP),
                "aspect_ratio": choice(RATIOS, "auto leaves the ratio to the model."),
                "resolution": choice(IMAGE_RESOLUTIONS, "default and cheapest work with every model."),
                "count": ("INT", {"default": 1, "min": 1, "max": 10, "tooltip": "The number of images, as one batch."}),
                "seed": SEED,
            },
            "optional": {"references": ("IMAGE", {"tooltip": "One image, or a batch for more references."})},
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    async def work(
        self,
        prompt: str,
        model: str,
        aspect_ratio: str,
        resolution: str,
        count: int,
        seed: int,
        references: torch.Tensor | None = None,
        node_id: str = "",
    ) -> tuple[torch.Tensor]:
        ratio = {} if aspect_ratio == RATIO_AUTO else {"aspectRatio": aspect_ratio}
        pictures = [] if references is None else list(references)
        async with connect() as looptake:
            show = Status(node_id)
            request = {**ratio, "count": count, "references": len(pictures)}
            chosen = choose(usable(await looptake.models("image")), model, request, resolution)
            body = {**start(chosen, "image", prompt, resolution, seed), **ratio}
            if count > 1:
                body["count"] = count
            if pictures:
                show("Uploading")
                body["references"] = [
                    await looptake.upload(f"reference-{number}.png", "image/png", png(picture))
                    for number, picture in enumerate(pictures, 1)
                ]
            outputs = await looptake.generate(body, show.state)
            show("Downloading")
            images = [read_image(await looptake.download(output["url"])) for output in outputs if output["kind"] == "image"]
            show("Done")
        size = images[0].size
        pixels = [np.asarray(image if image.size == size else image.resize(size), np.float32) / 255.0 for image in images]
        return (torch.from_numpy(np.stack(pixels)),)


class GenerateVideo(ModelNode):
    DESCRIPTION = "Makes a video from a prompt, or from a first and a last frame, with the video models of your Looptake server."
    RETURN_TYPES = ("VIDEO", "STRING")
    RETURN_NAMES = ("video", "url")
    OUTPUT_TOOLTIPS = ("The video, with its sound.", "The address of the video in Looptake. It can expire.")

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "prompt": text_input("What happens in the video.", multiline=True),
                "model": model_input("video", MODEL_TOOLTIP),
                "seconds": ("INT", {"default": 5, "min": 1, "max": 60, "tooltip": "The length. Each model has its own lengths."}),
                "aspect_ratio": choice(RATIOS, "auto takes the ratio nearest to the first frame, else the one of the model."),
                "resolution": choice(VIDEO_RESOLUTIONS, "default and cheapest work with every model."),
                "sound": (
                    "BOOLEAN",
                    {"default": True, "tooltip": "Off makes a video without sound. Not every model makes sound."},
                ),
                "seed": SEED,
            },
            "optional": {
                "first_frame": ("IMAGE", {"tooltip": "The image that the video starts on."}),
                "last_frame": ("IMAGE", {"tooltip": "The image that the video ends on."}),
            },
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    async def work(
        self,
        prompt: str,
        model: str,
        seconds: int,
        aspect_ratio: str,
        resolution: str,
        sound: bool,
        seed: int,
        first_frame: torch.Tensor | None = None,
        last_frame: torch.Tensor | None = None,
        node_id: str = "",
    ) -> tuple[Any, str]:
        ratio = None if aspect_ratio == RATIO_AUTO else aspect_ratio
        given = {"firstFrame": first_frame, "lastFrame": last_frame}
        frames = {name: frame[0] for name, frame in given.items() if frame is not None}
        async with connect() as looptake:
            show = Status(node_id)
            request = {"aspectRatio": ratio, "seconds": seconds, **dict.fromkeys(frames, True)}
            chosen = choose(await looptake.models("video"), model, request, resolution)
            if ratio is None and frames:
                height, width, _ = next(iter(frames.values())).shape
                ratio = nearest_ratio(width, height, chosen["aspectRatios"])
            body = {**start(chosen, "video", prompt, resolution, seed), "seconds": seconds}
            if ratio:
                body["aspectRatio"] = ratio
            if not sound:
                body["audio"] = False
            for name, frame in frames.items():
                show("Uploading")
                body[name] = await looptake.upload(f"{name}.png", "image/png", png(frame))
            outputs = await looptake.generate(body, show.state)
            show("Downloading")
            url = next(output["url"] for output in outputs if output["kind"] == "video")
            video = await looptake.download(url)
            show("Done")
        return InputImpl.VideoFromFile(io.BytesIO(video)), url


class GenerateAudio(ModelNode):
    DESCRIPTION = "Speaks a text, or makes a music track, with the speech and music models of your Looptake server."
    RETURN_TYPES = ("AUDIO",)

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "prompt": text_input("The text to speak, or what the music sounds like.", multiline=True),
                "model": model_input(
                    "speech,music",
                    "A speech model speaks the prompt. A music model makes a track. auto is the cheapest speech model.",
                ),
                "voice": text_input("The name of a voice of the speech model. Empty takes its default voice."),
                "seed": SEED,
            },
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    async def work(self, prompt: str, model: str, voice: str, seed: int, node_id: str = "") -> tuple[dict[str, Any]]:
        voice = voice.strip()
        async with connect() as looptake:
            show = Status(node_id)
            speech = await looptake.models("speech")
            chosen = choose(speech if model == AUTO else speech + await looptake.models("music"), model, {})
            body = start(chosen, chosen["kind"], prompt, DEFAULT, seed)
            if voice and voice not in chosen.get("voices", []):
                voices = ", ".join(chosen.get("voices", [])) or "no voices to choose from"
                raise LooptakeError(f"{chosen['id']} does not have the voice {voice}. It has {voices}.")
            if voice:
                body["voice"] = voice
            outputs = await looptake.generate(body, show.state)
            show("Downloading")
            audio = await looptake.download(next(output["url"] for output in outputs if output["kind"] == "audio"))
            show("Done")
        return (read_audio(audio),)


class SaveToLooptake(Node):
    DESCRIPTION = "Puts images or a video in the asset library of Looptake, so that a production can use them as shots."
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("urls",)
    OUTPUT_TOOLTIPS = ("The addresses of the files in Looptake, one on each line.",)

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {"name": text_input("The name in the asset library.", "ComfyUI")},
            "optional": {
                "images": ("IMAGE", {"tooltip": "One image or a batch. Each one is a file in the library."}),
                "video": ("VIDEO", {"tooltip": "A video. It goes out as MP4 with H.264."}),
            },
            "hidden": {"node_id": "UNIQUE_ID"},
        }

    async def work(self, name: str, images: torch.Tensor | None = None, video: Any = None, node_id: str = "") -> dict[str, Any]:
        name = name.strip() or "ComfyUI"
        pictures = [] if images is None else list(images)
        if not pictures and video is None:
            raise LooptakeError("Connect images or a video to Save to Looptake.")
        urls = []
        async with connect() as looptake:
            show = Status(node_id)
            show("Uploading")
            for number, picture in enumerate(pictures, 1):
                title = f"{name} {number}" if len(pictures) > 1 else name
                urls.append(await looptake.upload(f"{title}.png", "image/png", png(picture)))
            if video is not None:
                urls.append(await looptake.upload(f"{name}.mp4", "video/mp4", mp4(video)))
            show(f"Saved in Looptake: {len(urls)}")
        return {"ui": {"text": urls}, "result": ("\n".join(urls),)}


class Status:
    """What the node shows while it works."""

    STEPS = ("Uploading", "Queued", "Generating", "Downloading", "Done")

    def __init__(self, node_id: str):
        self._node_id = node_id
        self._bar = ProgressBar(len(self.STEPS))

    def __call__(self, step: str, detail: str = "") -> None:
        if step in self.STEPS:
            self._bar.update_absolute(self.STEPS.index(step) + 1)
        PromptServer.instance.send_progress_text(step + detail, self._node_id)

    def state(self, status: str, seconds: float) -> None:
        self("Queued" if status == "queued" else "Generating", f", {seconds:.0f} s")


def start(model: dict[str, Any], kind: str, prompt: str, resolution: str, seed: int) -> dict[str, Any]:
    """The part of the request that is the same for each kind."""
    if not prompt.strip():
        raise LooptakeError("Write a prompt.")
    log.info("Looptake runs %s", model["id"])
    body: dict[str, Any] = {"kind": kind, "models": [model["id"]], "prompt": prompt.strip()}
    if resolution == CHEAPEST:
        body["draft"] = True
    elif resolution != DEFAULT:
        body["tier"] = resolution
    if "seed" in model.get("params", []):
        body["seed"] = seed
    return body


def png(picture: torch.Tensor) -> bytes:
    """An image as a PNG. It has no metadata, so the workflow does not go out with it."""
    pixels = np.clip(picture.cpu().numpy() * 255.0, 0, 255).round().astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(pixels).save(buffer, "PNG")
    return buffer.getvalue()


def mp4(video: Any) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "video.mp4"
        video.save_to(str(path), format="mp4", codec="h264")
        return path.read_bytes()


def read_image(data: bytes) -> Image.Image:
    try:
        return Image.open(io.BytesIO(data)).convert("RGB")
    except UnidentifiedImageError:
        raise LooptakeError("The model made a file that is not an image. Choose another model.") from None


def read_audio(data: bytes) -> dict[str, Any]:
    with av.open(io.BytesIO(data)) as file:
        rate = file.streams.audio[0].rate
        resampler = av.AudioResampler(format="fltp", rate=rate)
        # The last None gives the samples that the resampler still holds.
        frames = [part.to_ndarray() for frame in [*file.decode(audio=0), None] for part in resampler.resample(frame)]
    return {"waveform": torch.from_numpy(np.concatenate(frames, axis=1)).unsqueeze(0), "sample_rate": rate}


NODE_CLASS_MAPPINGS: dict[str, Callable[..., Any]] = {
    "LooptakeGenerateImage": GenerateImage,
    "LooptakeGenerateVideo": GenerateVideo,
    "LooptakeGenerateAudio": GenerateAudio,
    "LooptakeSave": SaveToLooptake,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "LooptakeGenerateImage": "Generate Image (Looptake)",
    "LooptakeGenerateVideo": "Generate Video (Looptake)",
    "LooptakeGenerateAudio": "Generate Speech or Music (Looptake)",
    "LooptakeSave": "Save to Looptake",
}
