"""Calculation and statistics handling for one Better Energy Meter.

Read-only on all input statistics: this module only reads statistics of the
configured sources and price entities. It writes exclusively to the chain's
own external statistics ("better_energy_meter:<entry>_energy" / "_cost"), and Home
Assistant itself rejects external statistics whose id does not start with the
integration's domain.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
    valid_entity_id,
)
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_utc_time_change,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .const import (
    ALGORITHM_VERSION,
    CONF_KEEP_HISTORY,
    CONF_PRICES,
    CONF_SOURCES,
    DEFAULT_KEEP_HISTORY,
    DOMAIN,
    ENERGY_UNIT,
    LOOKBACK,
    PRICE_CARRY_WINDOW,
    UPDATE_MINUTES,
    UPDATE_SECOND,
)
from .timeline import (
    HOUR,
    HourValues,
    PricePeriod,
    PriceValues,
    Source,
    active_index,
    calculate,
    config_hash,
    floor_hour,
    hour_range,
    prices_from_config,
    resolve_prices,
    segment_range,
    sources_from_config,
)

_LOGGER = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
STORE_VERSION = 1
# 5-minute statistics are only read for this recent window.
FIVE_MINUTE_WINDOW = LOOKBACK + HOUR


@dataclass
class _SourceRef:
    """Reference point for the live value of the active source."""

    statistic_id: str
    state: float | None


class BetterEnergyMeter:
    """One chain of meter sources and price periods."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize."""
        self.hass = hass
        self.entry = entry
        self.sources: list[Source] = sources_from_config(entry.options.get(CONF_SOURCES, []))
        self.prices: list[PricePeriod] = prices_from_config(entry.options.get(CONF_PRICES, []))
        key = entry.entry_id.lower()
        self.energy_statistic_id = f"{DOMAIN}:{key}_energy"
        self.cost_statistic_id = f"{DOMAIN}:{key}_cost"
        self.currency = hass.config.currency
        self.keep_history: bool = entry.options.get(CONF_KEEP_HISTORY, DEFAULT_KEEP_HISTORY)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []

        # Results of the last calculation.
        self.written_energy: float | None = None
        self.written_cost: float | None = None
        self.last_calculated: datetime | None = None
        self.hours_without_price = 0
        self.hours_from_history = 0
        self.negative_hours: set[datetime] = set()
        self._last_price: float | None = None
        self._ref: _SourceRef | None = None

        # Live values.
        self.live_energy: float | None = None
        self.live_price: float | None = None

    # ------------------------------------------------------------------ setup

    async def async_start(self) -> None:
        """Start periodic updates and state tracking."""
        self._unsubs.append(
            async_track_utc_time_change(
                self.hass,
                self._async_timer,
                minute=list(UPDATE_MINUTES),
                second=UPDATE_SECOND,
            )
        )
        tracked = {s.statistic_id for s in self.sources if valid_entity_id(s.statistic_id)} | {
            p.entity_id for p in self.prices if p.entity_id
        }
        if tracked:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, sorted(tracked), self._async_state_changed
                )
            )
        self._unsubs.append(async_at_started(self.hass, self._async_started))

    async def async_stop(self) -> None:
        """Stop updates."""
        while self._unsubs:
            self._unsubs.pop()()

    async def _async_started(self, _hass: HomeAssistant) -> None:
        await self.async_update()

    async def _async_timer(self, _now: datetime) -> None:
        await self.async_update()

    @callback
    def async_add_listener(self, update_callback: Callable[[], None]) -> CALLBACK_TYPE:
        """Register a callback for new values."""
        self._listeners.append(update_callback)

        @callback
        def remove() -> None:
            self._listeners.remove(update_callback)

        return remove

    @callback
    def _notify(self) -> None:
        for update_callback in list(self._listeners):
            update_callback()

    # ---------------------------------------------------------------- helpers

    def _assert_own(self, statistic_id: str) -> None:
        """Guard: never write or clear statistics that do not belong to this chain."""
        if statistic_id not in (self.energy_statistic_id, self.cost_statistic_id):
            raise RuntimeError(f"Refusing to modify foreign statistic {statistic_id}")

    async def _db(self, func: Callable[..., Any], *args: Any) -> Any:
        return await get_instance(self.hass).async_add_executor_job(func, *args)

    async def _read(
        self,
        statistic_id: str,
        start: datetime,
        end: datetime | None,
        period: str,
        types: set[str],
        units: dict[str, str] | None,
    ) -> list[dict[str, Any]]:
        if end is not None and end <= start:
            return []
        result = await self._db(
            statistics_during_period,
            self.hass,
            start,
            end,
            {statistic_id},
            period,
            units,
            types,
        )
        return list(result.get(statistic_id, []))

    @staticmethod
    def _start(row: dict[str, Any]) -> datetime:
        value = row["start"]
        if isinstance(value, datetime):
            return value.astimezone(UTC)
        return datetime.fromtimestamp(value, UTC)

    @property
    def config_hash(self) -> str:
        """Hash of the configuration that defines the series."""
        return config_hash(self.sources, self.prices, ALGORITHM_VERSION)

    def metadata(self) -> tuple[StatisticMetaData, StatisticMetaData]:
        """Return metadata for the energy and cost statistics."""
        title = self.entry.title
        energy: dict[str, Any] = {
            "has_sum": True,
            "name": f"{title} energy",
            "source": DOMAIN,
            "statistic_id": self.energy_statistic_id,
            "unit_class": EnergyConverter.UNIT_CLASS,
            "unit_of_measurement": ENERGY_UNIT,
        }
        cost: dict[str, Any] = {
            "has_sum": True,
            "name": f"{title} cost",
            "source": DOMAIN,
            "statistic_id": self.cost_statistic_id,
            "unit_class": None,
            "unit_of_measurement": self.currency,
        }
        for meta in (energy, cost):
            meta["mean_type"] = StatisticMeanType.NONE
        return energy, cost  # type: ignore[return-value]

    # ------------------------------------------------------------ calculation

    async def async_update(self, full: bool = False, keep_history: bool | None = None) -> None:
        """Recalculate (incrementally, or fully on request or config change).

        keep_history overrides the entry setting for this run only.
        """
        if not self.sources:
            return
        keep = self.keep_history if keep_history is None else keep_history
        async with self._lock:
            try:
                await self._async_update_locked(full, keep)
            except Exception:
                _LOGGER.exception("Better Energy Meter '%s': update failed", self.entry.title)
                return
        self._update_live()
        self._notify()

    async def _async_update_locked(self, full: bool, keep: bool) -> None:
        now = dt_util.utcnow()
        hour_now = floor_hour(now)
        first_since = self.sources[0].since
        stored = await self._store.async_load() or {}
        if stored.get("hash") != self.config_hash:
            full = True

        base_energy = base_cost = 0.0
        window_start: datetime | None = None
        if not full:
            window = await self._incremental_window(hour_now)
            if window is None:
                full = True
            else:
                window_start, base_energy, base_cost = window

        if full:
            calc_start = first_since or EPOCH
        else:
            assert window_start is not None
            calc_start = window_start

        energy_data = await self._read_sources(calc_start, now, hour_now)
        # Values of the last calculation, read before anything is cleared. They
        # fill hours for which an input has no statistic (for example deleted).
        kept_energy, kept_price = await self._read_kept(calc_start) if keep else ({}, {})

        if full and first_since is None:
            known = [
                h for values in energy_data.values() for h in (*values.hourly, *values.five_minute)
            ] + [h for h in kept_energy if active_index(self.sources, h) is not None]
            if not known:
                _LOGGER.info("Better Energy Meter '%s': no source statistics yet", self.entry.title)
                return
            calc_start = min(known)

        hours = hour_range(calc_start, hour_now)
        price_data = await self._read_prices(calc_start, now, hour_now, full)
        hour_prices = resolve_prices(hours, self.prices, price_data, kept_price)
        result = calculate(
            hours,
            self.sources,
            energy_data,
            hour_prices,
            base_energy,
            base_cost,
            skip_leading_empty=full and first_since is None,
            kept_energy=kept_energy,
        )

        energy_meta, cost_meta = self.metadata()
        self._assert_own(energy_meta["statistic_id"])
        self._assert_own(cost_meta["statistic_id"])
        if full:
            get_instance(self.hass).async_clear_statistics(
                [self.energy_statistic_id, self.cost_statistic_id]
            )
        if result.rows:
            async_add_external_statistics(
                self.hass,
                energy_meta,
                [
                    StatisticData(start=row.start, state=row.energy_sum, sum=row.energy_sum)
                    for row in result.rows
                ],
            )
            async_add_external_statistics(
                self.hass,
                cost_meta,
                [
                    StatisticData(start=row.start, state=row.cost_sum, sum=row.cost_sum)
                    for row in result.rows
                ],
            )
            self.written_energy = result.rows[-1].energy_sum
            self.written_cost = result.rows[-1].cost_sum
            self._last_price = result.rows[-1].price
        elif full:
            self.written_energy = self.written_cost = None
        if full:
            self.hours_without_price = result.hours_without_price
            self.hours_from_history = result.hours_from_history
            if result.hours_from_history:
                _LOGGER.info(
                    "Better Energy Meter '%s': %s hour(s) kept from the last calculation, "
                    "because their input statistics are missing",
                    self.entry.title,
                    result.hours_from_history,
                )
        else:
            self.hours_without_price = max(self.hours_without_price, result.hours_without_price)
        new_negative = set(result.negative_hours) - self.negative_hours
        if full:
            self.negative_hours = set(result.negative_hours)
        else:
            self.negative_hours |= new_negative
        if new_negative:
            _LOGGER.warning(
                "Better Energy Meter '%s': negative consumption in %s hour(s), first at %s. "
                "A source with state_class 'total' without 'last_reset' counts a meter "
                "reset as negative consumption. Correct the source statistic under "
                "Developer tools > Statistics, then press Recalculate",
                self.entry.title,
                len(new_negative),
                min(new_negative).isoformat(),
            )
        if result.hours_without_price:
            _LOGGER.warning(
                "Better Energy Meter '%s': %s hour(s) with consumption but without a price "
                "(cost counted as 0). Check the price periods.",
                self.entry.title,
                result.hours_without_price,
            )
        self.last_calculated = now
        await self._store.async_save({"hash": self.config_hash})
        _LOGGER.debug(
            "Better Energy Meter '%s': %s calculation, %s rows from %s",
            self.entry.title,
            "full" if full else "incremental",
            len(result.rows),
            calc_start,
        )

    async def _read_kept(
        self, start: datetime
    ) -> tuple[dict[datetime, float], dict[datetime, float]]:
        """Return energy and price per hour from the chain's own statistics."""
        energy = {
            self._start(row): float(row["change"])
            for row in await self._read(
                self.energy_statistic_id, start, None, "hour", {"change"}, None
            )
            if row.get("change") is not None
        }
        cost = {
            self._start(row): float(row["change"])
            for row in await self._read(
                self.cost_statistic_id, start, None, "hour", {"change"}, None
            )
            if row.get("change") is not None
        }
        price = {
            hour: cost[hour] / value
            for hour, value in energy.items()
            if hour in cost and abs(value) > 1e-9
        }
        return energy, price

    async def _incremental_window(self, hour_now: datetime) -> tuple[datetime, float, float] | None:
        """Return (window start, energy sum before, cost sum before) or None."""
        count = int(LOOKBACK / HOUR) + 3
        energy_rows = (
            await self._db(
                get_last_statistics,
                self.hass,
                count,
                self.energy_statistic_id,
                False,
                {"sum"},
            )
        ).get(self.energy_statistic_id, [])
        cost_rows = (
            await self._db(
                get_last_statistics,
                self.hass,
                count,
                self.cost_statistic_id,
                False,
                {"sum"},
            )
        ).get(self.cost_statistic_id, [])
        if not energy_rows or not cost_rows:
            return None
        last_start = self._start(energy_rows[0])
        window_start = min(last_start, hour_now) - LOOKBACK
        energy_before = [r for r in energy_rows if self._start(r) < window_start]
        cost_before = [r for r in cost_rows if self._start(r) < window_start]
        if not energy_before or not cost_before:
            return None
        if self._start(energy_before[0]) != self._start(cost_before[0]):
            return None
        if self._start(energy_before[0]) != window_start - HOUR:
            return None
        return (
            window_start,
            float(energy_before[0]["sum"]),
            float(cost_before[0]["sum"]),
        )

    async def _read_sources(
        self, calc_start: datetime, now: datetime, hour_now: datetime
    ) -> dict[str, HourValues]:
        """Read hourly and recent 5-minute energy changes of all sources."""
        data: dict[str, HourValues] = {}
        five_from = hour_now - FIVE_MINUTE_WINDOW
        self._ref = None
        active_now = active_index(self.sources, hour_now)
        for index, source in enumerate(self.sources):
            seg_start, seg_end = segment_range(self.sources, index)
            start = max(seg_start or EPOCH, calc_start)
            end = seg_end
            if end is not None and end <= start:
                continue
            values = data.setdefault(source.statistic_id, HourValues())
            for row in await self._read(
                source.statistic_id,
                start,
                end,
                "hour",
                {"change"},
                {"energy": ENERGY_UNIT},
            ):
                if row.get("change") is not None:
                    values.hourly[self._start(row)] = float(row["change"])
            five_rows = await self._read(
                source.statistic_id,
                max(start, five_from),
                end,
                "5minute",
                {"change", "state"},
                {"energy": ENERGY_UNIT},
            )
            for row in five_rows:
                if row.get("change") is None:
                    continue
                hour = floor_hour(self._start(row))
                values.five_minute[hour] = values.five_minute.get(hour, 0.0) + float(row["change"])
            if index == active_now:
                last_state = next(
                    (float(r["state"]) for r in reversed(five_rows) if r.get("state") is not None),
                    None,
                )
                self._ref = _SourceRef(statistic_id=source.statistic_id, state=last_state)
        return data

    async def _read_prices(
        self, calc_start: datetime, now: datetime, hour_now: datetime, full: bool
    ) -> dict[str, PriceValues]:
        """Read hourly and recent 5-minute means of all price entities."""
        data: dict[str, PriceValues] = {}
        five_from = hour_now - FIVE_MINUTE_WINDOW
        for index, period in enumerate(self.prices):
            if period.entity_id is None:
                continue
            seg_start, seg_end = segment_range(self.prices, index)
            lower = calc_start if full else calc_start - PRICE_CARRY_WINDOW
            start = max(seg_start or EPOCH, lower)
            if seg_end is not None and seg_end <= start:
                continue
            values = data.setdefault(period.entity_id, PriceValues())
            for row in await self._read(period.entity_id, start, seg_end, "hour", {"mean"}, None):
                if row.get("mean") is not None:
                    values.hourly[self._start(row)] = float(row["mean"]) * period.factor
            sums: dict[datetime, list[float]] = {}
            for row in await self._read(
                period.entity_id,
                max(start, five_from),
                seg_end,
                "5minute",
                {"mean"},
                None,
            ):
                if row.get("mean") is not None:
                    sums.setdefault(floor_hour(self._start(row)), []).append(
                        float(row["mean"]) * period.factor
                    )
            for hour, means in sums.items():
                values.five_minute[hour] = sum(means) / len(means)
            values.current = self._state_value(period.entity_id, period.factor)
        return data

    # ------------------------------------------------------------------- live

    def _state_value(self, entity_id: str, factor: float = 1.0) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        try:
            return float(state.state) * factor
        except ValueError:
            return None

    def _energy_state_kwh(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id)
        value = self._state_value(entity_id)
        if state is None or value is None:
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit in (None, ENERGY_UNIT):
            return value
        try:
            return EnergyConverter.convert(value, unit, ENERGY_UNIT)
        except Exception:  # noqa: BLE001
            return None

    @callback
    def _update_live(self) -> None:
        now = dt_util.utcnow()
        # Energy: last written total + growth of the active source since the
        # last 5-minute statistic that went into that total.
        live = self.written_energy
        index = active_index(self.sources, floor_hour(now))
        if (
            live is not None
            and index is not None
            and self._ref is not None
            and self._ref.state is not None
            and self._ref.statistic_id == self.sources[index].statistic_id
            and valid_entity_id(self._ref.statistic_id)
        ):
            current = self._energy_state_kwh(self._ref.statistic_id)
            if current is not None:
                live += max(0.0, current - self._ref.state)
        self.live_energy = live

        # Price: active period at this moment.
        price_index = active_index(self.prices, now)
        price: float | None = None
        if price_index is not None:
            period = self.prices[price_index]
            if period.is_fixed:
                price = period.price
            elif period.entity_id:
                price = self._state_value(period.entity_id, period.factor)
        self.live_price = price if price is not None else self._last_price

    @callback
    def _async_state_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._update_live()
        self._notify()

    @property
    def active_source(self) -> str | None:
        """Statistic id of the source active now."""
        index = active_index(self.sources, floor_hour(dt_util.utcnow()))
        return None if index is None else self.sources[index].statistic_id

    @property
    def active_price(self) -> str | None:
        """Description of the price period active now."""
        index = active_index(self.prices, dt_util.utcnow())
        if index is None:
            return None
        period = self.prices[index]
        return "fixed" if period.is_fixed else period.entity_id

    async def async_remove(self) -> None:
        """Remove the chain's own statistics and stored state."""
        self._assert_own(self.energy_statistic_id)
        self._assert_own(self.cost_statistic_id)
        get_instance(self.hass).async_clear_statistics(
            [self.energy_statistic_id, self.cost_statistic_id]
        )
        await self._store.async_remove()
