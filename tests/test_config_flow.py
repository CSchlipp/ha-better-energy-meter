"""Tests for the options flow (add and remove sources and price periods)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.better_energy_meter.const import DOMAIN

try:  # Home Assistant 2026.12+: official harness
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:  # older Home Assistant: pytest-homeassistant-custom-component
    from pytest_homeassistant_custom_component.common import MockConfigEntry


def _options() -> dict[str, Any]:
    return {
        "sources": [
            {"since": None, "statistic_id": "sensor.meter_old"},
            {"since": "2026-12-04T00:00:00+00:00", "statistic_id": "sensor.meter_new"},
        ],
        "prices": [
            {"since": None, "price": 0.30},
            {"since": "2026-12-05T00:00:00+00:00", "entity_id": "sensor.price", "factor": 0.01},
        ],
    }


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    """A loaded chain without statistics."""
    await hass.config.async_set_time_zone("UTC")
    hass.config.currency = "EUR"
    entry = MockConfigEntry(domain=DOMAIN, title="Grid import", options=_options())
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _open(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_add_source_sorted_and_floored(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """A new source is stored in UTC, floored to the hour, and sorted by start."""
    result = await _open(hass, entry, "add_source")
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-02 10:45:00", "statistic_id": "sensor.ir_reader"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["sources"] == [
        {"since": None, "statistic_id": "sensor.meter_old"},
        {"since": "2026-12-02T10:00:00+00:00", "statistic_id": "sensor.ir_reader"},
        {"since": "2026-12-04T00:00:00+00:00", "statistic_id": "sensor.meter_new"},
    ]


async def test_add_source_duplicate_start(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Two sources cannot start at the same hour."""
    result = await _open(hass, entry, "add_source")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-04 00:30:00", "statistic_id": "sensor.other"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"since": "since_exists"}


async def test_remove_source(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Sources can be removed, but at least one must remain."""
    result = await _open(hass, entry, "remove_source")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"items": ["0", "1"]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "keep_one_source"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"items": ["0"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["sources"] == [
        {"since": "2026-12-04T00:00:00+00:00", "statistic_id": "sensor.meter_new"}
    ]


async def test_add_price_entity_and_errors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """A price period needs exactly one of price and price sensor."""
    result = await _open(hass, entry, "add_price")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-06 12:00:00", "factor": 1.0}
    )
    assert result["errors"] == {"base": "price_choice"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-05 00:00:00", "price": 0.2, "factor": 1.0}
    )
    assert result["errors"] == {"since": "since_exists"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"since": "2026-12-06 12:00:00", "price_entity": "sensor.tariff", "factor": 0.01},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["prices"][-1] == {
        "since": "2026-12-06T12:00:00+00:00",
        "entity_id": "sensor.tariff",
        "factor": 0.01,
    }


async def test_remove_price(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Price periods can be removed, but at least one must remain."""
    result = await _open(hass, entry, "remove_price")
    assert result["type"] is FlowResultType.FORM
    labels = [option["label"] for option in result["data_schema"].schema["items"].config["options"]]
    assert labels == ["start → 0.3", "2026-12-05 00:00 → sensor.price × 0.01"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"items": ["0", "1"]}
    )
    assert result["errors"] == {"base": "keep_one_price"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"items": ["1"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["prices"] == [{"since": None, "price": 0.3}]


# Selector types for which the Home Assistant frontend can compute a start
# value (frontend 20261125.5, computeInitialHaFormData). A required field with
# any other selector and no default makes the frontend show an empty form.
FRONTEND_PREFILL = {
    "action", "addon", "area", "attribute", "boolean", "choose", "color_rgb",
    "color_temp", "condition", "constant", "country", "date", "datetime", "device",
    "device_class", "duration", "entity", "file", "icon", "label", "language",
    "media", "number", "numeric_threshold", "object", "select", "serial_port",
    "state", "state_class", "target", "template", "text", "theme", "time", "trigger",
}  # fmt: skip


def _unsafe_required_fields(schema) -> list[str]:
    from homeassistant.helpers.selector import Selector
    import voluptuous as vol

    unsafe = []
    for key, value in schema.schema.items():
        has_default = getattr(key, "default", vol.UNDEFINED) is not vol.UNDEFINED
        if (
            isinstance(key, vol.Required)
            and not has_default
            and isinstance(value, Selector)
            and value.selector_type not in FRONTEND_PREFILL
        ):
            unsafe.append(f"{key}: {value.selector_type}")
    return unsafe


async def test_forms_render_in_frontend(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """No form has a required field that the frontend cannot prefill.

    Regression test: a required statistic selector gave an empty setup dialog.
    """
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert _unsafe_required_fields(result["data_schema"]) == []
    for step in ("add_source", "remove_source", "add_price", "remove_price", "settings"):
        result = await _open(hass, entry, step)
        assert result["type"] is FlowResultType.FORM, step
        assert _unsafe_required_fields(result["data_schema"]) == [], step
        hass.config_entries.options.async_abort(result["flow_id"])


async def test_statistic_is_checked_by_the_flow(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """The statistic field is optional in the schema, so the flow checks it."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Grid import", "price": 0.3, "factor": 1.0}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"statistic_id": "statistic_required"}
    # The form shows the input again, so the user does not lose it.
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }
    assert suggested == {"name": "Grid import", "price": 0.3, "factor": 1.0}

    result = await _open(hass, entry, "add_source")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-09 00:00:00"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"statistic_id": "statistic_required"}
