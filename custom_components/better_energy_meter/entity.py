"""Base entity for Better Energy Meter."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import BetterEnergyMeter


class BetterEnergyMeterEntity(Entity):
    """Common base: one device per chain, updates pushed by the chain."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, chain: BetterEnergyMeter, key: str) -> None:
        """Initialize."""
        self.chain = chain
        self._attr_unique_id = f"{chain.entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, chain.entry.entry_id)},
            name=chain.entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to chain updates."""
        self.async_on_remove(self.chain.async_add_listener(self.async_write_ha_state))
