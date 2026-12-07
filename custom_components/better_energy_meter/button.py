"""Recalculate button for Better Energy Meter."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BetterEnergyMeterConfigEntry
from .coordinator import BetterEnergyMeter
from .entity import BetterEnergyMeterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BetterEnergyMeterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button."""
    async_add_entities([RecalculateButton(entry.runtime_data)])


class RecalculateButton(BetterEnergyMeterEntity, ButtonEntity):
    """Rebuild the chain's statistics from scratch."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, chain: BetterEnergyMeter) -> None:
        """Initialize."""
        super().__init__(chain, "recalculate")

    async def async_press(self) -> None:
        """Run a full rebuild."""
        await self.chain.async_update(full=True)
