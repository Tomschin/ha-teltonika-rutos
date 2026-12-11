"""Test setup: load the integration's pure modules without Home Assistant.

parse.py, catalog.py, rights.py, redact.py and estimate.py import nothing from Home Assistant, so they
are loaded straight from the source folder under the package name ``rutos``
(the package ``__init__`` needs Home Assistant and is skipped).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "custom_components" / "teltonika_rutos"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load(name: str) -> types.ModuleType:
    full = f"rutos.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, SOURCE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


package = types.ModuleType("rutos")
package.__path__ = [str(SOURCE)]
sys.modules.setdefault("rutos", package)
redact = _load("redact")
parse = _load("parse")
catalog = _load("catalog")
rights = _load("rights")
estimate = _load("estimate")


def load_fixture(model: str, endpoint: str) -> Any:
    """Data part of an endpoint's answer, e.g. load_fixture("rutc50", "io/status")."""
    path = FIXTURES / model / (endpoint.replace("/", "__") + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def rutc50():
    """Loader for the RUTC50 (RutOS 7.24) fixtures."""
    return lambda endpoint: load_fixture("rutc50", endpoint)
