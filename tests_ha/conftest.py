"""Fixtures for tests against a real Home Assistant core."""

from pathlib import Path
import sys

import pytest

ROOT = str(Path(__file__).parents[1])


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    # The hass fixture puts the plugin's testing_config (with its own, empty
    # custom_components package) first on sys.path; this repository's must win.
    sys.path.insert(0, ROOT)
    sys.modules.pop("custom_components", None)
    yield
    sys.path.remove(ROOT)
