"""Pure calculation logic for Better Energy Meter (no Home Assistant imports)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
import json
from typing import Any

HOUR = timedelta(hours=1)


def floor_hour(value: datetime) -> datetime:
    """Return the start of the UTC hour that contains value."""
    value = value.astimezone(UTC)
    return value.replace(minute=0, second=0, microsecond=0)


def parse_since(value: str | None) -> datetime | None:
    """Parse a stored 'since' value (ISO string with timezone) or None."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"'since' must include a timezone: {value}")
    return floor_hour(parsed)


@dataclass(frozen=True)
class Source:
    """One meter sensor, active from 'since' until the next source starts."""

    since: datetime | None  # None = from the first available statistic
    statistic_id: str


@dataclass(frozen=True)
class PricePeriod:
    """One price, active from 'since' until the next period starts."""

    since: datetime | None  # None = from the beginning
    price: float | None = None
    entity_id: str | None = None
    factor: float = 1.0

    @property
    def is_fixed(self) -> bool:
        """Return True for a fixed price."""
        return self.price is not None


def sources_from_config(items: Iterable[Mapping[str, Any]]) -> list[Source]:
    """Build a sorted source list from stored options."""
    sources = [
        Source(since=parse_since(item.get("since")), statistic_id=item["statistic_id"])
        for item in items
    ]
    return _sorted_by_since(sources)


def prices_from_config(items: Iterable[Mapping[str, Any]]) -> list[PricePeriod]:
    """Build a sorted price list from stored options."""
    prices = [
        PricePeriod(
            since=parse_since(item.get("since")),
            price=None if item.get("price") is None else float(item["price"]),
            entity_id=item.get("entity_id"),
            factor=float(item.get("factor", 1.0)),
        )
        for item in items
    ]
    return _sorted_by_since(prices)


def _sorted_by_since[T: (Source, PricePeriod)](items: list[T]) -> list[T]:
    minimum = datetime.min.replace(tzinfo=UTC)
    return sorted(items, key=lambda item: item.since or minimum)


def config_hash(sources: Sequence[Source], prices: Sequence[PricePeriod], version: int) -> str:
    """Return a stable hash of everything that changes the calculated series."""
    payload = {
        "version": version,
        "sources": [[s.since.isoformat() if s.since else None, s.statistic_id] for s in sources],
        "prices": [
            [
                p.since.isoformat() if p.since else None,
                p.price,
                p.entity_id,
                p.factor,
            ]
            for p in prices
        ],
    }
    raw = json.dumps(payload, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()


def active_index[T: (Source, PricePeriod)](items: Sequence[T], hour: datetime) -> int | None:
    """Return the index of the item active at 'hour', or None before the first."""
    result: int | None = None
    for index, item in enumerate(items):
        if item.since is None or item.since <= hour:
            result = index
        else:
            break
    return result


def segment_range(
    items: Sequence[Source] | Sequence[PricePeriod], index: int
) -> tuple[datetime | None, datetime | None]:
    """Return [start, end) of the segment at index (None = open)."""
    start = items[index].since
    end = items[index + 1].since if index + 1 < len(items) else None
    return start, end


def hour_range(start: datetime, end_inclusive: datetime) -> list[datetime]:
    """Return all hour starts from start to end_inclusive."""
    hours: list[datetime] = []
    current = floor_hour(start)
    last = floor_hour(end_inclusive)
    while current <= last:
        hours.append(current)
        current += HOUR
    return hours


@dataclass
class HourValues:
    """Energy change per hour for one statistic, from hourly and 5-minute data."""

    hourly: dict[datetime, float] = field(default_factory=dict)
    five_minute: dict[datetime, float] = field(default_factory=dict)

    def energy(self, hour: datetime) -> float | None:
        """Return the energy for an hour; hourly data wins over 5-minute data."""
        if hour in self.hourly:
            return self.hourly[hour]
        if hour in self.five_minute:
            return self.five_minute[hour]
        return None


@dataclass
class PriceValues:
    """Price data for one price entity (already multiplied by the factor)."""

    hourly: dict[datetime, float] = field(default_factory=dict)
    five_minute: dict[datetime, float] = field(default_factory=dict)
    current: float | None = None


@dataclass
class Row:
    """One calculated hour."""

    start: datetime
    energy: float
    energy_sum: float
    price: float | None
    cost_sum: float


@dataclass
class Result:
    """Result of a calculation run."""

    rows: list[Row]
    hours_without_price: int
    hours_from_history: int = 0
    negative_hours: list[datetime] = field(default_factory=list)


def resolve_prices(
    hours: Sequence[datetime],
    prices: Sequence[PricePeriod],
    price_data: Mapping[str, PriceValues],
    kept: Mapping[datetime, float] | None = None,
) -> dict[datetime, float | None]:
    """Return the price for each hour.

    Fixed periods use their value. Entity periods use the hourly mean, then the
    mean of the 5-minute means, then the price kept from the last calculation
    (only if "kept" is given), then the last known value of the same period
    (carried forward), then the first later value of the same period (carried
    back), then the entity's current value.
    """
    kept = kept or {}
    result: dict[datetime, float | None] = {}
    by_period: dict[int, list[datetime]] = {}
    for hour in hours:
        index = active_index(prices, hour)
        if index is None:
            result[hour] = None
            continue
        period = prices[index]
        if period.is_fixed:
            result[hour] = period.price
        else:
            by_period.setdefault(index, []).append(hour)

    for index, period_hours in by_period.items():
        period = prices[index]
        data = price_data.get(period.entity_id or "", PriceValues())
        start, _ = segment_range(prices, index)
        # Last known value before the first requested hour, inside this period.
        last_known: float | None = None
        first_hour = period_hours[0]
        earlier = [h for h in data.hourly if h < first_hour and (start is None or h >= start)]
        if earlier:
            last_known = data.hourly[max(earlier)]
        values: dict[datetime, float | None] = {}
        for hour in period_hours:
            value = data.hourly.get(hour, data.five_minute.get(hour))
            if value is None:
                value = kept.get(hour)
            if value is None:
                value = last_known
            else:
                last_known = value
            values[hour] = value
        # Carry the first known value back over leading gaps.
        first_value = next((v for v in values.values() if v is not None), None)
        if first_value is None:
            first_value = data.current
        for hour in period_hours:
            if values[hour] is None:
                values[hour] = first_value
            result[hour] = values[hour]
    return result


def calculate(
    hours: Sequence[datetime],
    sources: Sequence[Source],
    energy_data: Mapping[str, HourValues],
    hour_prices: Mapping[datetime, float | None],
    base_energy: float,
    base_cost: float,
    skip_leading_empty: bool,
    kept_energy: Mapping[datetime, float] | None = None,
) -> Result:
    """Calculate cumulative energy and cost rows for the given hours.

    Each hour takes its energy from the source that is active at the start of
    that hour. If that source has no statistic for the hour (for example
    because its statistics were deleted), the energy kept from the last
    calculation is used, if "kept_energy" is given. Hours before the first data
    of the chain are skipped when skip_leading_empty is set (full rebuild with
    an open-ended first source).
    """
    kept_energy = kept_energy or {}
    rows: list[Row] = []
    energy_sum = base_energy
    cost_sum = base_cost
    without_price = 0
    from_history = 0
    negative: list[datetime] = []
    started = not skip_leading_empty
    for hour in hours:
        index = active_index(sources, hour)
        energy: float | None = None
        if index is not None:
            energy = energy_data.get(sources[index].statistic_id, HourValues()).energy(hour)
            if energy is None and hour in kept_energy:
                energy = kept_energy[hour]
                if energy:
                    from_history += 1
        if not started:
            if energy is None:
                continue
            started = True
        energy = energy or 0.0
        if energy < -1e-6:
            negative.append(hour)
        price = hour_prices.get(hour)
        energy_sum += energy
        if price is None:
            if energy:
                without_price += 1
        else:
            cost_sum += energy * price
        rows.append(
            Row(
                start=hour,
                energy=energy,
                energy_sum=energy_sum,
                price=price,
                cost_sum=cost_sum,
            )
        )
    return Result(
        rows=rows,
        hours_without_price=without_price,
        hours_from_history=from_history,
        negative_hours=negative,
    )
