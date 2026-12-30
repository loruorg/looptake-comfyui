"""Loads the client and the model rules as a package, without ComfyUI."""

import importlib.util
import sys
import types
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

package = types.ModuleType("looptake_nodes")
package.__path__ = [str(ROOT)]
sys.modules["looptake_nodes"] = package
for name in ("client", "models"):
    spec = importlib.util.spec_from_file_location(f"looptake_nodes.{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

from fake_looptake import FakeLooptake


@pytest.fixture
def fake() -> FakeLooptake:
    return FakeLooptake()


@pytest.fixture
async def server(fake: FakeLooptake) -> AsyncIterator[str]:
    async with TestServer(fake.app()) as running:
        yield str(running.make_url("/api/v1"))


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    client = sys.modules["looptake_nodes.client"]
    monkeypatch.setattr(client, "FIRST_PAUSE_SECONDS", 0.01)
    monkeypatch.setattr(client, "FIRST_POLL_SECONDS", 0.01)
    monkeypatch.setattr(client, "TICK_SECONDS", 0.01)
