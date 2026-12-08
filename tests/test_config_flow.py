"""Tests for the options flow (add and remove sources and price periods)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.better_energy_meter.const import DOMAIN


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


ENERGY = {"state_class": "total_increasing", "device_class": "energy", "unit_of_measurement": "kWh"}


def _set_sensors(hass: HomeAssistant) -> None:
    """Sensors the flow can check (the recorder lists them from their state)."""
    hass.states.async_set("sensor.ir_reader", "18000", ENERGY)
    hass.states.async_set("sensor.other", "5", ENERGY)
    hass.states.async_set(
        "sensor.temperature", "21", {"state_class": "measurement", "unit_of_measurement": "°C"}
    )
    hass.states.async_set(
        "sensor.gas",
        "3000",
        {"state_class": "total_increasing", "device_class": "gas", "unit_of_measurement": "m³"},
    )
    hass.states.async_set(
        "sensor.tariff", "31.5", {"state_class": "measurement", "unit_of_measurement": "ct/kWh"}
    )
    hass.states.async_set(
        "sensor.price_mwh", "120", {"state_class": "measurement", "unit_of_measurement": "€/MWh"}
    )
    hass.states.async_set(
        "sensor.price_eur", "0.3", {"state_class": "measurement", "unit_of_measurement": "EUR"}
    )
    hass.states.async_set(
        "sensor.price_usd", "0.3", {"state_class": "measurement", "unit_of_measurement": "USD/kWh"}
    )
    hass.states.async_set("sensor.price_nostats", "0.3", {"unit_of_measurement": "EUR/kWh"})


@pytest.fixture
async def entry(hass: HomeAssistant) -> MockConfigEntry:
    """A loaded chain without statistics, plus sensors to choose from."""
    await hass.config.async_set_time_zone("UTC")
    hass.config.currency = "EUR"
    _set_sensors(hass)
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
    # No factor given: it comes from the unit of the sensor (ct/kWh -> 0.01).
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-06 12:00:00", "price_entity": "sensor.tariff"}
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


@pytest.mark.parametrize(
    ("statistic_id", "error"),
    [
        (None, "statistic_required"),
        ("better_energy_meter:abc_energy", "statistic_own"),
        ("sensor.does_not_exist", "statistic_unknown"),
        ("sensor.temperature", "statistic_no_sum"),
        ("sensor.gas", "statistic_not_energy"),
        ("sensor.ir_reader", None),
    ],
)
async def test_statistic_checks(
    hass: HomeAssistant, entry: MockConfigEntry, statistic_id: str | None, error: str | None
) -> None:
    """Only energy statistics with a total can be a meter source."""
    result = await _open(hass, entry, "add_source")
    data = {"since": "2026-12-09 00:00:00"}
    if statistic_id:
        data["statistic_id"] = statistic_id
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    if error is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    else:
        assert result["errors"] == {"statistic_id": error}


async def test_statistic_of_deleted_sensor_is_accepted(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A statistic that exists only in the database (sensor deleted) is valid."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.db_schema import Statistics
    from homeassistant.components.recorder.models import StatisticMeanType
    from pytest_homeassistant.components.recorder.common import async_wait_recording_done

    get_instance(hass).async_import_statistics(
        {
            "has_sum": True,
            "mean_type": StatisticMeanType.NONE,
            "name": None,
            "source": "recorder",
            "statistic_id": "sensor.meter_removed",
            "unit_class": "energy",
            "unit_of_measurement": "Wh",
        },
        [{"start": datetime(2026, 1, 1, tzinfo=UTC), "state": 1.0, "sum": 1.0}],
        Statistics,
    )
    await async_wait_recording_done(hass)
    assert hass.states.get("sensor.meter_removed") is None
    result = await _open(hass, entry, "add_source")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-09 00:00:00", "statistic_id": "sensor.meter_removed"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("data", "errors", "factor"),
    [
        ({"price_entity": "sensor.tariff"}, None, 0.01),
        ({"price_entity": "sensor.price_mwh"}, None, 0.001),
        ({"price_entity": "sensor.tariff", "factor": 0.02}, None, 0.02),
        ({"price_entity": "sensor.price_eur"}, {"price_entity": "price_unit"}, None),
        ({"price_entity": "sensor.price_eur", "factor": 1.0}, None, 1.0),
        ({"price_entity": "sensor.price_usd"}, {"price_entity": "price_unit"}, None),
        ({"price_entity": "sensor.price_nostats"}, {"price_entity": "price_no_statistics"}, None),
        ({"price_entity": "sensor.tariff", "factor": 0}, {"factor": "factor_invalid"}, None),
    ],
)
async def test_price_sensor_checks(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    data: dict[str, Any],
    errors: dict[str, str] | None,
    factor: float | None,
) -> None:
    """Price sensors need a price unit (or a factor) and statistics."""
    result = await _open(hass, entry, "add_price")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2026-12-09 00:00:00", **data}
    )
    if errors is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options["prices"][-1]["factor"] == pytest.approx(factor)
    else:
        assert result["errors"] == errors
        assert result["description_placeholders"] == {"currency": "EUR"}


async def test_price_list_is_filtered_by_unit(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The price sensor list only offers price units in the HA currency."""
    result = await _open(hass, entry, "add_price")
    config = result["data_schema"].schema["price_entity"].config
    units = config["filter"][0]["unit_of_measurement"]
    assert {"EUR/kWh", "€/kWh", "ct/kWh", "EUR/MWh"} <= set(units)
    assert "USD/kWh" not in units
    # The price sensor of the integration itself is not offered.
    assert "sensor.grid_import_price" in config["exclude_entities"]


async def test_user_step_name_required(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The name must not be empty."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "  ", "statistic_id": "sensor.ir_reader", "price": 0.3}
    )
    assert result["errors"] == {"name": "name_required"}
