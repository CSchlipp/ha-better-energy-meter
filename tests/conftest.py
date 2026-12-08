"""Fixtures for Better Energy Meter tests (official `pytest-homeassistant`)."""

import pytest


@pytest.fixture(autouse=True)
def auto_recorder(recorder_mock, enable_custom_integrations):
    """Set up the recorder before hass and allow loading custom_components."""
    return
