"""Unit tests for the pure calculation logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.better_energy_meter.timeline import (
    HourValues,
    PricePeriod,
    PriceValues,
    Source,
    active_index,
    calculate,
    config_hash,
    floor_hour,
    hour_range,
    parse_since,
    resolve_prices,
)

H = timedelta(hours=1)
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def test_floor_and_parse() -> None:
    """Times are floored to the UTC hour; naive times are rejected."""
    assert floor_hour(datetime(2026, 12, 1, 10, 59, 59, tzinfo=UTC)) == T0 + 10 * H
    assert parse_since("2026-12-01T11:30:00+01:00") == T0 + 10 * H
    assert parse_since(None) is None
    with pytest.raises(ValueError):
        parse_since("2026-12-01T10:00:00")


def test_active_index() -> None:
    """The last item that started at or before the hour is active."""
    items = [Source(None, "a"), Source(T0 + 2 * H, "b"), Source(T0 + 5 * H, "c")]
    assert active_index(items, T0) == 0
    assert active_index(items, T0 + 2 * H) == 1
    assert active_index(items, T0 + 9 * H) == 2
    assert active_index([Source(T0 + H, "x")], T0) is None


def test_hourly_wins_over_five_minute() -> None:
    """Hourly data is used when present, 5-minute data otherwise."""
    values = HourValues(hourly={T0: 1.0}, five_minute={T0: 9.0, T0 + H: 0.4})
    assert values.energy(T0) == 1.0
    assert values.energy(T0 + H) == 0.4
    assert values.energy(T0 + 2 * H) is None


def test_resolve_prices_carry_forward_and_back() -> None:
    """Gaps in price statistics are filled within the same period only."""
    prices = [
        PricePeriod(None, price=0.3),
        PricePeriod(T0 + 2 * H, entity_id="sensor.p"),
        PricePeriod(T0 + 6 * H, price=0.2),
    ]
    data = {"sensor.p": PriceValues(hourly={T0 + 3 * H: 0.5, T0 + 4 * H: 0.6}, current=0.9)}
    hours = hour_range(T0, T0 + 7 * H)
    result = resolve_prices(hours, prices, data)
    assert [result[h] for h in hours] == [0.3, 0.3, 0.5, 0.5, 0.6, 0.6, 0.2, 0.2]


def test_resolve_prices_falls_back_to_current() -> None:
    """Without any statistics the current value of the price sensor is used."""
    prices = [PricePeriod(None, entity_id="sensor.p")]
    data = {"sensor.p": PriceValues(current=0.42)}
    assert resolve_prices([T0], prices, data) == {T0: 0.42}


def test_calculate_switch_and_missing_price() -> None:
    """Each hour takes the active source; hours without price add no cost."""
    sources = [Source(None, "a"), Source(T0 + 2 * H, "b")]
    energy = {
        "a": HourValues(hourly={T0: 1.0, T0 + H: 1.0, T0 + 2 * H: 7.0}),
        "b": HourValues(hourly={T0 + 2 * H: 2.0, T0 + 3 * H: 2.0}),
    }
    hours = hour_range(T0 - 2 * H, T0 + 3 * H)
    prices = {T0: 0.5, T0 + H: 0.5, T0 + 2 * H: None, T0 + 3 * H: 1.0}
    result = calculate(hours, sources, energy, prices, 0.0, 0.0, skip_leading_empty=True)
    assert [r.start for r in result.rows] == [T0, T0 + H, T0 + 2 * H, T0 + 3 * H]
    assert [r.energy_sum for r in result.rows] == [1.0, 2.0, 4.0, 6.0]
    assert result.rows[-1].cost_sum == pytest.approx(0.5 + 0.5 + 2.0)
    assert result.hours_without_price == 1


def test_config_hash_changes_with_timeline() -> None:
    """Any change of sources, prices or algorithm version changes the hash."""
    sources = [Source(None, "a")]
    prices = [PricePeriod(None, price=0.3)]
    base = config_hash(sources, prices, 1)
    assert base == config_hash(sources, prices, 1)
    assert base != config_hash(sources, [PricePeriod(None, price=0.31)], 1)
    assert base != config_hash([Source(T0, "a")], prices, 1)
    assert base != config_hash(sources, prices, 2)


def test_calculate_uses_kept_energy_only_for_missing_hours() -> None:
    """Kept values fill hours without source data; source data always wins."""
    sources = [Source(None, "a")]
    energy = {"a": HourValues(hourly={T0 + H: 5.0})}
    kept = {T0: 1.0, T0 + H: 9.0, T0 + 2 * H: 0.0}
    hours = hour_range(T0, T0 + 2 * H)
    prices = dict.fromkeys(hours, 1.0)
    result = calculate(hours, sources, energy, prices, 0.0, 0.0, False, kept_energy=kept)
    assert [r.energy for r in result.rows] == [1.0, 5.0, 0.0]
    assert result.hours_from_history == 1


def test_calculate_kept_energy_not_used_before_first_source() -> None:
    """Hours outside the timeline are never filled from kept values."""
    sources = [Source(T0 + H, "a")]
    kept = {T0: 3.0, T0 + H: 2.0}
    hours = hour_range(T0, T0 + H)
    result = calculate(hours, sources, {}, {}, 0.0, 0.0, False, kept_energy=kept)
    assert [r.energy for r in result.rows] == [0.0, 2.0]


def test_resolve_prices_kept_before_carry_forward() -> None:
    """A kept price fills a gap before carry-forward; fixed prices ignore it."""
    prices = [PricePeriod(None, price=0.3), PricePeriod(T0 + H, entity_id="sensor.p")]
    data = {"sensor.p": PriceValues(hourly={T0 + H: 0.5})}
    kept = {T0: 0.9, T0 + 2 * H: 0.7}
    hours = hour_range(T0, T0 + 3 * H)
    result = resolve_prices(hours, prices, data, kept)
    assert [result[h] for h in hours] == [0.3, 0.5, 0.7, 0.7]


def test_calculate_reports_negative_hours() -> None:
    """Hours with negative energy (for example a reset of a 'total' sensor) are reported."""
    sources = [Source(None, "a")]
    energy = {"a": HourValues(hourly={T0: 1.0, T0 + H: -18000.0, T0 + 2 * H: 0.5})}
    hours = hour_range(T0, T0 + 2 * H)
    result = calculate(hours, sources, energy, dict.fromkeys(hours, 0.3), 0.0, 0.0, False)
    assert result.negative_hours == [T0 + H]
