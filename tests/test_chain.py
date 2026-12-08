"""End-to-end tests against the real Home Assistant recorder."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.db_schema import (
    Statistics,
    StatisticsMeta,
    StatisticsShortTerm,
)
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.recorder.util import session_scope
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.better_energy_meter.const import DOMAIN

H = timedelta(hours=1)
NOW = datetime(2026, 12, 7, 10, 17, tzinfo=UTC)


def _meta(statistic_id: str, unit: str, has_sum: bool) -> dict[str, Any]:
    return {
        "has_sum": has_sum,
        "mean_type": StatisticMeanType.NONE if has_sum else StatisticMeanType.ARITHMETIC,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic_id,
        "unit_class": "energy" if unit in ("kWh", "Wh") else None,
        "unit_of_measurement": unit,
    }


def _meter_rows(start: datetime, hours: int, per_hour: float, state0: float, step=H):
    rows, state, total = [], state0, 0.0
    for i in range(hours):
        state += per_hour
        total += per_hour
        rows.append({"start": start + i * step, "state": state, "sum": total})
    return rows


async def _import(hass, metadata, rows, table=Statistics):
    get_instance(hass).async_import_statistics(metadata, rows, table)


async def _seed_sources(hass: HomeAssistant) -> None:
    """Three sensors for one grid connection plus a price sensor.

    meter_old : Dec 1-3, 1 kWh/h (only statistics left, entity deleted)
    ir_reader : same meter, 2 kWh/h, runs in parallel from Dec 3 (overlap must
                not be double counted), active in the chain from Dec 4
    meter_new : new meter reporting Wh, 0.5 kWh/h from Dec 6, plus 5-minute
                rows for the running hour (3 x 0.1 kWh)
    price     : ct/kWh, hourly mean 40 from Dec 5 00:00 to Dec 6 05:00 only
    """
    dec1 = datetime(2026, 12, 1, tzinfo=UTC)
    dec3 = datetime(2026, 12, 3, tzinfo=UTC)
    dec5 = datetime(2026, 12, 5, tzinfo=UTC)
    dec6 = datetime(2026, 12, 6, tzinfo=UTC)
    await _import(hass, _meta("sensor.meter_old", "kWh", True), _meter_rows(dec1, 72, 1.0, 18000))
    await _import(hass, _meta("sensor.ir_reader", "kWh", True), _meter_rows(dec3, 72, 2.0, 18048))
    hour_now = NOW.replace(minute=0)
    new_hours = int((hour_now - dec6) / H)  # Dec 6 00:00 .. Dec 7 09:00
    new_rows = [
        {"start": r["start"], "state": r["state"] * 1000, "sum": r["sum"] * 1000}
        for r in _meter_rows(dec6, new_hours, 0.5, 0.0)
    ]
    await _import(hass, _meta("sensor.meter_new", "Wh", True), new_rows)
    last_sum = new_rows[-1]["sum"]
    # 5-minute rows as HA writes them: 09:55 (end of last full hour), then
    # 10:00, 10:05, 10:10 with 0.1 kWh each.
    five = [{"start": hour_now - timedelta(minutes=5), "state": last_sum, "sum": last_sum}] + [
        {
            "start": hour_now + timedelta(minutes=5 * i),
            "state": last_sum + 100 * (i + 1),
            "sum": last_sum + 100 * (i + 1),
        }
        for i in range(3)
    ]
    await _import(hass, _meta("sensor.meter_new", "Wh", True), five, StatisticsShortTerm)
    price_rows = [
        {"start": dec5 + i * H, "mean": 40.0, "min": 40.0, "max": 40.0} for i in range(30)
    ]
    await _import(hass, _meta("sensor.price", "ct/kWh", False), price_rows)
    await async_wait_recording_done(hass)


def _options() -> dict[str, Any]:
    return {
        "sources": [
            {"since": None, "statistic_id": "sensor.meter_old"},
            {"since": "2026-12-04T00:00:00+00:00", "statistic_id": "sensor.ir_reader"},
            {"since": "2026-12-06T00:00:00+00:00", "statistic_id": "sensor.meter_new"},
        ],
        "prices": [
            {"since": None, "price": 0.30},
            {
                "since": "2026-12-05T00:00:00+00:00",
                "entity_id": "sensor.price",
                "factor": 0.01,
            },
            {"since": "2026-12-06T12:00:00+00:00", "price": 0.25},
        ],
    }


def _snapshot(hass: HomeAssistant) -> list[tuple]:
    """All statistics rows and metadata that do not belong to better_energy_meter."""
    with session_scope(hass=hass, read_only=True) as session:
        meta = {
            m.id: (m.statistic_id, m.source, m.unit_of_measurement, m.has_sum)
            for m in session.query(StatisticsMeta).all()
            if not m.statistic_id.startswith(f"{DOMAIN}:")
        }
        rows: list[tuple] = sorted(meta.values())
        for table in (Statistics, StatisticsShortTerm):
            for r in session.query(table).all():
                if r.metadata_id in meta:
                    rows.append(
                        (
                            table.__tablename__,
                            meta[r.metadata_id][0],
                            r.start_ts,
                            r.state,
                            r.sum,
                            r.mean,
                            r.min,
                            r.max,
                            r.last_reset_ts,
                        )
                    )
        return sorted(rows, key=repr)


async def _own(hass: HomeAssistant, entry: MockConfigEntry) -> tuple[list, list]:
    key = entry.entry_id.lower()
    ids = {f"{DOMAIN}:{key}_energy", f"{DOMAIN}:{key}_cost"}
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2000, 1, 1, tzinfo=UTC),
        None,
        ids,
        "hour",
        None,
        {"sum", "state"},
    )
    return result.get(f"{DOMAIN}:{key}_energy", []), result.get(f"{DOMAIN}:{key}_cost", [])


async def _setup(hass: HomeAssistant, options: dict[str, Any]) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Grid import", options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    return entry


EXPECTED_ENERGY = 72 * 1.0 + 48 * 2.0 + 34 * 0.5 + 0.3  # 185.3
EXPECTED_COST = (
    72 * 1.0 * 0.30  # Dec 1-3 fixed
    + 48 * 0.30  # Dec 4 ir_reader, fixed
    + 48 * 0.40  # Dec 5 price sensor 40 ct
    + 6 * 0.40  # Dec 6 00-11: no price statistics after 05:00 -> carried forward
    + (22 * 0.5 + 0.3) * 0.25  # Dec 6 12:00 .. now: fixed 0.25
)


async def test_full_chain(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Build the chain and check totals, row count and untouched inputs."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    before = _snapshot(hass)
    assert len(before) == 4 + 72 + 72 + 34 + 4 + 30  # metadata + all input rows

    entry = await _setup(hass, _options())

    energy, cost = await _own(hass, entry)
    assert len(energy) == 6 * 24 + 11  # Dec 1 00:00 .. Dec 7 10:00 (running hour)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY)
    assert cost[-1]["sum"] == pytest.approx(EXPECTED_COST)
    # Overlap of meter_old and ir_reader on Dec 3 is not double counted.
    by_start = {datetime.fromtimestamp(r["start"], UTC): r["sum"] for r in energy}
    assert by_start[datetime(2026, 12, 3, 23, tzinfo=UTC)] == pytest.approx(72)
    assert by_start[datetime(2026, 12, 4, 0, tzinfo=UTC)] == pytest.approx(74)

    chain = entry.runtime_data
    assert chain.hours_without_price == 0
    assert float(hass.states.get("sensor.grid_import_cost_total").state) == pytest.approx(
        EXPECTED_COST
    )

    # Input statistics are byte-for-byte unchanged.
    assert _snapshot(hass) == before


async def test_incremental_matches_full(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """An incremental update after new data equals a full rebuild."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())

    # Rest of the running hour arrives as hourly statistic, plus next hour 5-min.
    hour_now = NOW.replace(minute=0)
    base_wh = (34 * 0.5) * 1000
    await _import(
        hass,
        _meta("sensor.meter_new", "Wh", True),
        [{"start": hour_now, "state": base_wh + 600, "sum": base_wh + 600}],
    )
    rest = [
        {
            "start": hour_now + timedelta(minutes=5 * i),
            "state": base_wh + min(100 * (i + 1), 600),
            "sum": base_wh + min(100 * (i + 1), 600),
        }
        for i in range(3, 12)
    ] + [{"start": hour_now + H, "state": base_wh + 700, "sum": base_wh + 700}]
    await _import(hass, _meta("sensor.meter_new", "Wh", True), rest, StatisticsShortTerm)
    await async_wait_recording_done(hass)
    freezer.move_to(NOW + timedelta(hours=1))
    input_before_update = _snapshot(hass)

    chain = entry.runtime_data
    await chain.async_update()
    await async_wait_recording_done(hass)
    inc_energy, inc_cost = await _own(hass, entry)

    await chain.async_update(full=True)
    await async_wait_recording_done(hass)
    full_energy, full_cost = await _own(hass, entry)

    assert [r["sum"] for r in inc_energy] == pytest.approx([r["sum"] for r in full_energy])
    assert [r["sum"] for r in inc_cost] == pytest.approx([r["sum"] for r in full_cost])
    assert inc_energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY - 0.3 + 0.6 + 0.1)
    assert _snapshot(hass) == input_before_update


async def test_price_change_in_past_rebuilds_cost(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Adding a past price period through the options flow rebuilds the cost."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    before = _snapshot(hass)

    await hass.config.async_set_time_zone("UTC")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "add_price"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"since": "2026-12-02 00:00:00", "price": 0.50, "factor": 1.0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    _, cost = await _own(hass, entry)
    # Dec 2-3 (48 kWh) now cost 0.50 instead of 0.30, and so does Dec 4
    # (48 kWh), because the new period runs until the next one (Dec 5).
    expected = EXPECTED_COST + 48 * 0.20 + 48 * 0.20
    assert cost[-1]["sum"] == pytest.approx(expected)
    assert _snapshot(hass) == before


async def test_live_energy_follows_active_source(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The live sensor adds growth of the active source since the last 5-minute row."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    last_5min_wh = 34 * 0.5 * 1000 + 300
    hass.states.async_set("sensor.meter_new", str(last_5min_wh), {"unit_of_measurement": "Wh"})
    entry = await _setup(hass, _options())

    state = hass.states.get("sensor.grid_import_energy_total")
    assert float(state.state) == pytest.approx(EXPECTED_ENERGY)
    assert state.attributes["active_source"] == "sensor.meter_new"

    hass.states.async_set(
        "sensor.meter_new", str(last_5min_wh + 250), {"unit_of_measurement": "Wh"}
    )
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.grid_import_energy_total").state) == pytest.approx(
        EXPECTED_ENERGY + 0.25
    )
    assert float(hass.states.get("sensor.grid_import_price").state) == pytest.approx(0.25)
    assert entry.state.name == "LOADED"


async def test_config_flow_creates_entry(recorder_mock: Recorder, hass: HomeAssistant) -> None:
    """The user step stores first source and first price."""
    await _seed_sources(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Grid import",
            "statistic_id": "sensor.meter_old",
            "price": 0.3,
            "price_entity": "sensor.price",
        },
    )
    assert result["errors"] == {"base": "price_choice"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Grid import", "statistic_id": "sensor.meter_old", "price": 0.3},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {
        "sources": [{"since": None, "statistic_id": "sensor.meter_old"}],
        "prices": [{"since": None, "price": 0.3}],
    }


async def test_remove_entry_clears_only_own_statistics(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Deleting the chain removes its own statistics and nothing else."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    before = _snapshot(hass)
    entry = await _setup(hass, _options())
    assert (await _own(hass, entry))[0]

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert await _own(hass, entry) == ([], [])
    assert _snapshot(hass) == before


async def test_reload_without_change_keeps_series(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A restart (reload) with the same timeline updates incrementally."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    first = await _own(hass, entry)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    second = await _own(hass, entry)
    assert [r["sum"] for r in second[0]] == pytest.approx([r["sum"] for r in first[0]])
    assert [r["sum"] for r in second[1]] == pytest.approx([r["sum"] for r in first[1]])


async def test_guard_refuses_foreign_statistics(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The chain refuses to write or clear any statistic but its own."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    with pytest.raises(RuntimeError):
        entry.runtime_data._assert_own("sensor.meter_old")


async def test_recalculate_action(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The recalculate action rebuilds and leaves inputs untouched."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    before = _snapshot(hass)
    entry = await _setup(hass, _options())
    await hass.services.async_call(
        DOMAIN, "recalculate", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await async_wait_recording_done(hass)
    energy, cost = await _own(hass, entry)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY)
    assert cost[-1]["sum"] == pytest.approx(EXPECTED_COST)
    assert _snapshot(hass) == before


async def _delete_input(hass: HomeAssistant, statistic_id: str) -> None:
    """Delete an input statistic, as the user does under Developer tools."""
    get_instance(hass).async_clear_statistics([statistic_id])
    await async_wait_recording_done(hass)


def _same_series(rows: list, expected: list) -> None:
    assert [r["start"] for r in rows] == [r["start"] for r in expected]
    assert [r["sum"] for r in rows] == pytest.approx([r["sum"] for r in expected])


async def test_deleted_source_keeps_history_by_default(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Deleting the statistics of an old meter keeps its hours in the series.

    The rebuild is triggered by a timeline change (new price period in the
    future), which is the usual way a full rebuild happens.
    """
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await hass.config.async_set_time_zone("UTC")
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    energy_before, cost_before = await _own(hass, entry)

    await _delete_input(hass, "sensor.meter_old")
    inputs = _snapshot(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "add_price"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"since": "2027-01-01 00:00:00", "price": 0.27, "factor": 1.0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    energy, cost = await _own(hass, entry)
    _same_series(energy, energy_before)
    _same_series(cost, cost_before)
    assert entry.runtime_data.hours_from_history == 72
    assert hass.states.get("sensor.grid_import_energy_total").attributes["hours_from_history"] == 72
    assert _snapshot(hass) == inputs


async def test_rebuild_without_history_drops_deleted_hours(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """With keep_history off, a rebuild uses only the statistics that exist."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    await _delete_input(hass, "sensor.meter_old")
    inputs = _snapshot(hass)

    # Default (setting on): the action keeps the history.
    await hass.services.async_call(
        DOMAIN, "recalculate", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await async_wait_recording_done(hass)
    energy, _ = await _own(hass, entry)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY)

    # One-time override: only existing statistics.
    await hass.services.async_call(
        DOMAIN,
        "recalculate",
        {"config_entry_id": entry.entry_id, "keep_history": False},
        blocking=True,
    )
    await async_wait_recording_done(hass)
    energy, cost = await _own(hass, entry)
    assert datetime.fromtimestamp(energy[0]["start"], UTC) == datetime(2026, 12, 4, tzinfo=UTC)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY - 72)
    assert cost[-1]["sum"] == pytest.approx(EXPECTED_COST - 72 * 0.30)
    assert entry.runtime_data.hours_from_history == 0
    assert _snapshot(hass) == inputs


async def test_deleted_price_statistics_keep_cost(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Deleting the statistics of a price sensor keeps the calculated cost."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    _, cost_before = await _own(hass, entry)
    await _delete_input(hass, "sensor.price")

    await entry.runtime_data.async_update(full=True)
    await async_wait_recording_done(hass)
    _, cost = await _own(hass, entry)
    _same_series(cost, cost_before)
    assert entry.runtime_data.hours_without_price == 0

    # Without history the price sensor has no data and no state: no price.
    await entry.runtime_data.async_update(full=True, keep_history=False)
    await async_wait_recording_done(hass)
    _, cost = await _own(hass, entry)
    assert cost[-1]["sum"] == pytest.approx(EXPECTED_COST - 48 * 0.40 - 6 * 0.40)
    assert entry.runtime_data.hours_without_price == 36


async def test_keep_history_setting_off_applies_to_rebuild(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Turning the setting off keeps the series until the next full rebuild."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    await _seed_sources(hass)
    entry = await _setup(hass, _options())
    await _delete_input(hass, "sensor.meter_old")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"keep_history": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert entry.options["keep_history"] is False
    assert entry.options["sources"] == _options()["sources"]

    # The reload after the settings change does not rebuild: nothing is lost yet.
    energy, _ = await _own(hass, entry)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY)

    await hass.services.async_call(
        DOMAIN, "recalculate", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await async_wait_recording_done(hass)
    energy, _ = await _own(hass, entry)
    assert energy[-1]["sum"] == pytest.approx(EXPECTED_ENERGY - 72)


async def test_negative_hour_is_reported(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A reset of a 'total' sensor without last_reset gives a warning and an attribute."""
    freezer.move_to(NOW)
    hass.config.currency = "EUR"
    start = datetime(2026, 12, 7, 0, tzinfo=UTC)
    # Sum goes 1, 2, then drops to -100 (meter reset counted as negative), then -99.
    sums = [1.0, 2.0, -100.0, -99.0]
    await _import(
        hass,
        _meta("sensor.total_meter", "kWh", True),
        [{"start": start + i * H, "state": s, "sum": s} for i, s in enumerate(sums)],
    )
    await async_wait_recording_done(hass)
    await _setup(
        hass,
        {
            "sources": [{"since": None, "statistic_id": "sensor.total_meter"}],
            "prices": [{"since": None, "price": 0.3}],
        },
    )
    assert "negative consumption in 1 hour(s)" in caplog.text
    state = hass.states.get("sensor.grid_import_energy_total")
    assert state.attributes["negative_hours"] == 1
