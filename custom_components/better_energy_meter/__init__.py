"""Better Energy Meter: one continuous energy and cost series from changing meters and prices."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .const import ATTR_CONFIG_ENTRY_ID, ATTR_KEEP_HISTORY, DOMAIN, SERVICE_RECALCULATE
from .coordinator import BetterEnergyMeter

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]

type BetterEnergyMeterConfigEntry = ConfigEntry[BetterEnergyMeter]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

RECALCULATE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_KEEP_HISTORY): cv.boolean,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the recalculate action."""

    async def recalculate(call: ServiceCall) -> None:
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entries = [
            entry
            for entry in hass.config_entries.async_loaded_entries(DOMAIN)
            if entry_id is None or entry.entry_id == entry_id
        ]
        if entry_id is not None and not entries:
            raise ServiceValidationError(f"No loaded Better Energy Meter with id {entry_id}")
        keep_history = call.data.get(ATTR_KEEP_HISTORY)
        for entry in entries:
            await entry.runtime_data.async_update(full=True, keep_history=keep_history)

    hass.services.async_register(
        DOMAIN, SERVICE_RECALCULATE, recalculate, schema=RECALCULATE_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BetterEnergyMeterConfigEntry) -> bool:
    """Set up a chain."""
    chain = BetterEnergyMeter(hass, entry)
    entry.runtime_data = chain
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await chain.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: BetterEnergyMeterConfigEntry) -> None:
    """Reload after the timeline changed; the reload triggers a full rebuild."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BetterEnergyMeterConfigEntry) -> bool:
    """Unload a chain."""
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the chain's own statistics when the chain is deleted."""
    await BetterEnergyMeter(hass, entry).async_remove()
