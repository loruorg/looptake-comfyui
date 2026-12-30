import pytest
from fake_looptake import MODELS
from looptake_nodes.client import LooptakeError
from looptake_nodes.models import AUTO, CHEAPEST, choose, nearest_ratio, usable

IMAGES = usable([model for model in MODELS if model["kind"] == "image"])
VIDEOS = [model for model in MODELS if model["kind"] == "video"]


@pytest.mark.parametrize(
    ("models", "request_", "resolution", "expected"),
    [
        (IMAGES, {}, "default", "lab/image-b"),
        (IMAGES, {"aspectRatio": "16:9"}, "default", "lab/image-a"),
        (IMAGES, {"references": 1}, CHEAPEST, "lab/image-a"),
        (IMAGES, {}, "2K", "lab/image-a"),
        (VIDEOS, {"seconds": 2, "firstFrame": True}, "default", "lab/video-b"),
        (VIDEOS, {"seconds": 4}, "default", "lab/video-a"),
        (VIDEOS, {"seconds": 2, "firstFrame": True, "lastFrame": True}, "default", "lab/video-a"),
    ],
)
def test_auto_takes_the_cheapest_that_fits(models, request_, resolution, expected) -> None:
    assert choose(models, AUTO, request_, resolution)["id"] == expected


@pytest.mark.parametrize(
    ("wanted", "request_", "resolution", "words"),
    [
        ("lab/image-a", {"aspectRatio": "4:5"}, "default", "does not make 4:5. It makes 1:1, 16:9."),
        ("lab/image-a", {"references": 3}, "default", "takes at most 2 reference images."),
        ("lab/image-b", {"references": 1}, "default", "takes at most 0 reference images."),
        ("lab/image-b", {"count": 2}, "default", "makes at most 1 in one run."),
        ("lab/image-b", {}, "1K", "does not have the resolution 1K. It has low, high."),
        ("lab/video-b", {"seconds": 5}, "default", "does not make 5 seconds. It makes 1, 2."),
        ("lab/video-b", {"lastFrame": True}, "default", "does not take a last frame."),
        ("lab/gone", {}, "default", "cannot run lab/gone now"),
    ],
)
def test_a_problem_is_named_before_the_run(wanted, request_, resolution, words) -> None:
    with pytest.raises(LooptakeError, match=words.replace(".", r"\.")):
        choose(IMAGES + VIDEOS, wanted, request_, resolution)


def test_no_model_fits() -> None:
    with pytest.raises(LooptakeError, match="No model of your Looptake server"):
        choose(VIDEOS, AUTO, {"seconds": 60})


def test_the_nearest_ratio() -> None:
    assert nearest_ratio(1920, 1080, ["1:1", "16:9", "9:16"]) == "16:9"
    assert nearest_ratio(800, 1000, ["1:1", "3:4", "9:16"]) == "3:4"
    assert nearest_ratio(100, 100, []) is None
