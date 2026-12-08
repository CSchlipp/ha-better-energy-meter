"""Checks for statistics and price sensors chosen in the config and options flow."""

from __future__ import annotations

from typing import Any

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_list_statistic_ids
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.util.unit_conversion import EnergyConverter

from .const import DOMAIN
from .units import price_factor


async def _info(hass: HomeAssistant, statistic_id: str) -> dict[str, Any] | None:
    """Return statistic metadata (from the database or from a current sensor)."""
    infos = await async_list_statistic_ids(hass, {statistic_id})
    return next((info for info in infos if info["statistic_id"] == statistic_id), None)


async def async_check_statistic(hass: HomeAssistant, statistic_id: str | None) -> str | None:
    """Return an error key if the statistic cannot be a meter source."""
    if not statistic_id:
        return "statistic_required"
    if statistic_id.startswith(f"{DOMAIN}:"):
        return "statistic_own"
    info = await _info(hass, statistic_id)
    if info is None:
        return "statistic_unknown"
    if not info.get("has_sum"):
        return "statistic_no_sum"
    if info.get("unit_class") != EnergyConverter.UNIT_CLASS:
        return "statistic_not_energy"
    return None


async def async_check_price_entity(
    hass: HomeAssistant, entity_id: str, factor: float | None
) -> tuple[float | None, str | None]:
    """Check a price sensor; return (factor to <currency>/kWh, error key).

    Without a factor from the user, the factor comes from the unit of the
    sensor (for example 0.01 for ct/kWh).
    """
    info = await _info(hass, entity_id)
    state = hass.states.get(entity_id)
    unit = (info or {}).get("statistics_unit_of_measurement") or (
        state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    )
    if factor is None:
        factor = price_factor(unit, hass.config.currency)
        if factor is None:
            return None, "price_unit"
    elif factor <= 0:
        return None, "factor_invalid"
    if info is None or info.get("mean_type") in (None, StatisticMeanType.NONE):
        return None, "price_no_statistics"
    return factor, None
