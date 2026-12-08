"""Unit tests for price units and factors."""

from __future__ import annotations

import pytest

from custom_components.better_energy_meter.units import price_factor, price_units


@pytest.mark.parametrize(
    ("unit", "currency", "factor"),
    [
        ("EUR/kWh", "EUR", 1.0),
        ("€/kWh", "EUR", 1.0),
        ("ct/kWh", "EUR", 0.01),
        ("Cent/kWh", "EUR", 0.01),
        ("EUR/MWh", "EUR", 0.001),
        ("€/Wh", "EUR", 1000.0),
        ("ct/MWh", "EUR", 0.00001),
        (" EUR / kWh ", "EUR", 1.0),
        ("p/kWh", "GBP", 0.01),
        ("Rp./kWh", "CHF", 0.01),
        ("USD/kWh", "EUR", None),
        ("EUR", "EUR", None),
        ("EUR/m³", "EUR", None),
        (None, "EUR", None),
        ("", "EUR", None),
    ],
)
def test_price_factor(unit: str | None, currency: str, factor: float | None) -> None:
    """The factor converts a price unit to <currency>/kWh."""
    result = price_factor(unit, currency)
    if factor is None:
        assert result is None
    else:
        assert result == pytest.approx(factor)


def test_price_units_contains_all_combinations() -> None:
    """Every listed unit gives a factor in the same currency."""
    units = price_units("EUR")
    assert {"EUR/kWh", "€/kWh", "ct/kWh", "EUR/MWh", "€/Wh"} <= set(units)
    assert all(price_factor(unit, "EUR") is not None for unit in units)
    assert all(price_factor(unit, "USD") is None for unit in units if "EUR" in unit or "€" in unit)
