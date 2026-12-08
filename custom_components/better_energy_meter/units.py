"""Price units: which units are a price per energy, and the factor to <currency>/kWh."""

from __future__ import annotations

# Multiply a price per <energy unit> by this value to get the price per kWh.
ENERGY_TO_KWH: dict[str, float] = {"Wh": 1000.0, "kWh": 1.0, "MWh": 0.001}

# Symbols and sub-units (1/100) per currency code. The code itself is always
# accepted as the main unit.
CURRENCY_SYMBOLS: dict[str, tuple[str, ...]] = {
    "EUR": ("€",),
    "USD": ("$", "US$"),
    "GBP": ("£",),
    "CHF": ("Fr.", "SFr."),
    "SEK": ("kr",),
    "NOK": ("kr",),
    "DKK": ("kr",),
    "PLN": ("zł",),
    "CZK": ("Kč",),
    "AUD": ("$", "A$"),
    "CAD": ("$", "C$"),
    "NZD": ("$", "NZ$"),
}
CURRENCY_SUBUNITS: dict[str, tuple[str, ...]] = {
    "EUR": ("ct", "Cent", "cent", "c"),
    "USD": ("ct", "cent", "¢", "c"),
    "GBP": ("p", "pence"),
    "CHF": ("Rp.", "Rp", "Rappen"),
    "SEK": ("öre",),
    "NOK": ("øre",),
    "DKK": ("øre",),
    "PLN": ("gr",),
    "CZK": ("h",),
    "AUD": ("c", "ct", "cent", "¢"),
    "CAD": ("c", "ct", "cent", "¢"),
    "NZD": ("c", "ct", "cent", "¢"),
}


def _money_factors(currency: str) -> dict[str, float]:
    factors = {currency: 1.0}
    factors.update(dict.fromkeys(CURRENCY_SYMBOLS.get(currency, ()), 1.0))
    factors.update(dict.fromkeys(CURRENCY_SUBUNITS.get(currency, ()), 0.01))
    return factors


def price_units(currency: str) -> list[str]:
    """Return all units that are a price per energy in the given currency."""
    return [f"{money}/{energy}" for money in _money_factors(currency) for energy in ENERGY_TO_KWH]


def price_factor(unit: str | None, currency: str) -> float | None:
    """Return the factor from a price unit to <currency>/kWh, or None if unknown.

    Examples for EUR: "EUR/kWh" -> 1, "ct/kWh" -> 0.01, "EUR/MWh" -> 0.001.
    A price in another currency gives None.
    """
    if not unit or "/" not in unit:
        return None
    money, _, energy = unit.partition("/")
    money_factor = _money_factors(currency).get(money.strip())
    energy_factor = ENERGY_TO_KWH.get(energy.strip())
    if money_factor is None or energy_factor is None:
        return None
    return money_factor * energy_factor
