"""Fixtures for Better Energy Meter tests.

Works with the official `pytest-homeassistant` (HA 2026.12+) and with
`pytest-homeassistant-custom-component` (older HA versions).
"""

import pytest


@pytest.fixture(autouse=True)
def auto_recorder(recorder_mock, enable_custom_integrations):
    """Set up the recorder before hass and allow loading custom_components."""
    return
