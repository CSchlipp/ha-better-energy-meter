"""Constants for Better Energy Meter."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "better_energy_meter"

CONF_SOURCES: Final = "sources"
CONF_PRICES: Final = "prices"
CONF_SINCE: Final = "since"
CONF_STATISTIC_ID: Final = "statistic_id"
CONF_PRICE: Final = "price"
CONF_ENTITY_ID: Final = "entity_id"
CONF_FACTOR: Final = "factor"
CONF_KEEP_HISTORY: Final = "keep_history"
DEFAULT_KEEP_HISTORY: Final = True

SERVICE_RECALCULATE: Final = "recalculate"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_KEEP_HISTORY: Final = "keep_history"

# Bump when the calculation changes, so existing chains get a full rebuild.
ALGORITHM_VERSION: Final = 2

# Hours that are recalculated on every incremental update. Covers hourly
# statistics that Home Assistant compiles a little after the full hour.
LOOKBACK: Final = timedelta(hours=2)

# How far back an incremental update looks for the last known price of a
# price entity, to carry it forward into hours without price statistics.
PRICE_CARRY_WINDOW: Final = timedelta(days=2)

# Incremental updates run at these minutes (second 30), one minute after
# Home Assistant compiles its 5-minute statistics.
UPDATE_MINUTES: Final = tuple(range(1, 60, 5))
UPDATE_SECOND: Final = 30

ENERGY_UNIT: Final = "kWh"
