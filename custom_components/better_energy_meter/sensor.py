"""Live sensors for Better Energy Meter.

These sensors have no state_class on purpose: they are for display and
automations. The Energy dashboard uses the chain's external statistics.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BetterEnergyMeterConfigEntry
from .const import ENERGY_UNIT
from .coordinator import BetterEnergyMeter
from .entity import BetterEnergyMeterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BetterEnergyMeterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors."""
    chain = entry.runtime_data
    async_add_entities([EnergyTotalSensor(chain), CostTotalSensor(chain), PriceSensor(chain)])


class EnergyTotalSensor(BetterEnergyMeterEntity, SensorEntity):
    """Total energy of the chain, updated live from the active source."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = ENERGY_UNIT
    _attr_suggested_display_precision = 3

    def __init__(self, chain: BetterEnergyMeter) -> None:
        """Initialize."""
        super().__init__(chain, "energy_total")

    @property
    def native_value(self) -> float | None:
        """Return the live total."""
        return self.chain.live_energy

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details."""
        return {
            "active_source": self.chain.active_source,
            "statistic_id": self.chain.energy_statistic_id,
            "hours_from_history": self.chain.hours_from_history,
            "negative_hours": len(self.chain.negative_hours),
            "keep_history": self.chain.keep_history,
            "last_calculated": self.chain.last_calculated,
        }


class CostTotalSensor(BetterEnergyMeterEntity, SensorEntity):
    """Total cost of the chain (as of the last calculation)."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2

    def __init__(self, chain: BetterEnergyMeter) -> None:
        """Initialize."""
        super().__init__(chain, "cost_total")
        self._attr_native_unit_of_measurement = chain.currency

    @property
    def native_value(self) -> float | None:
        """Return the total cost."""
        return self.chain.written_cost

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details."""
        return {
            "statistic_id": self.chain.cost_statistic_id,
            "hours_without_price": self.chain.hours_without_price,
            "last_calculated": self.chain.last_calculated,
        }


class PriceSensor(BetterEnergyMeterEntity, SensorEntity):
    """Price that applies right now."""

    _attr_suggested_display_precision = 4

    def __init__(self, chain: BetterEnergyMeter) -> None:
        """Initialize."""
        super().__init__(chain, "price")
        self._attr_native_unit_of_measurement = f"{chain.currency}/{ENERGY_UNIT}"

    @property
    def native_value(self) -> float | None:
        """Return the current price."""
        return self.chain.live_price

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details."""
        return {"active_price": self.chain.active_price}
