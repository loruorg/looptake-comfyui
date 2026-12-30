"""Which model runs a request, and what each model can do. GET /models has the data."""

import math
from typing import Any

from .client import LooptakeError

AUTO = "auto (cheapest)"
DEFAULT = "default"
CHEAPEST = "cheapest"
RATIO_AUTO = "auto"

Model = dict[str, Any]


def usable(models: list[Model]) -> list[Model]:
    """Without the models that draw SVG files, which are not an image in ComfyUI."""
    return [model for model in models if "vector" not in model.get("tags", [])]


def choose(models: list[Model], wanted: str, request: dict[str, Any], resolution: str = DEFAULT) -> Model:
    """The model with this ID, or the cheapest one that can do the request."""
    if wanted != AUTO:
        model = next((model for model in models if model["id"] == wanted), None)
        if model is None:
            raise LooptakeError(f"Your Looptake server cannot run {wanted} now. Choose another model.")
        if reason := problem(model, request, resolution):
            raise LooptakeError(f"{wanted} {reason}")
        return model
    fitting = [model for model in models if not problem(model, request, resolution)]
    if not fitting:
        raise LooptakeError(
            "No model of your Looptake server can do this. Change the inputs, or connect a provider in Looptake under Settings, "
            "Providers."
        )
    return min(fitting, key=lambda model: price(model, resolution))


def problem(model: Model, request: dict[str, Any], resolution: str) -> str | None:
    """What the model cannot do, as the end of a sentence that starts with its name."""
    ratio, seconds, count = request.get("aspectRatio"), request.get("seconds"), request.get("count", 1)
    references = request.get("references", 0)
    if ratio and model["aspectRatios"] and ratio not in model["aspectRatios"]:
        return f"does not make {ratio}. It makes {', '.join(model['aspectRatios'])}."
    if seconds and model["durations"] and seconds not in model["durations"]:
        return f"does not make {seconds} seconds. It makes {', '.join(map(str, sorted(model['durations'])))}."
    if resolution not in (DEFAULT, CHEAPEST) and resolution not in tiers(model):
        return f"does not have the resolution {resolution}. It has {', '.join(tiers(model)) or 'one resolution: default'}."
    if count > (model.get("maxImages") or 1):
        return f"makes at most {model.get('maxImages') or 1} in one run."
    if references > (model["maxReferences"] if "reference" in model["inputs"] else 0):
        return f"takes at most {model['maxReferences']} reference images."
    if request.get("firstFrame") and "first_frame" not in model["inputs"]:
        return "does not take a first frame."
    if request.get("lastFrame") and "last_frame" not in model["inputs"]:
        return "does not take a last frame."
    return None


def tiers(model: Model) -> list[str]:
    return [tier for tier in model["price"]["rates"] if tier != "*"]


def price(model: Model, resolution: str) -> float:
    rates = model["price"]["rates"]
    if resolution in rates:
        return rates[resolution]
    return min(rates.values()) if resolution == CHEAPEST else next(iter(rates.values()))


def nearest_ratio(width: int, height: int, ratios: list[str]) -> str | None:
    """The ratio that crops the least from a picture of this size."""

    def distance(ratio: str) -> float:
        across, down = map(float, ratio.split(":"))
        return abs(math.log(across / down) - math.log(width / height))

    return min((ratio for ratio in ratios if ":" in ratio), key=distance, default=None)
