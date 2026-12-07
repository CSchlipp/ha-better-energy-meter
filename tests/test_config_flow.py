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
