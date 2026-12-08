"""Config and options flow for Better Energy Meter."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    CONF_ENTITY_ID,
    CONF_FACTOR,
    CONF_KEEP_HISTORY,
    CONF_PRICE,
    CONF_PRICES,
    CONF_SINCE,
    CONF_SOURCES,
    CONF_STATISTIC_ID,
    DEFAULT_KEEP_HISTORY,
    DOMAIN,
)
from .timeline import floor_hour
from .units import price_units
from .validation import async_check_price_entity, async_check_statistic

CONF_NAME = "name"
CONF_PRICE_ENTITY = "price_entity"
CONF_ITEMS = "items"


def _since_to_storage(value: str | None) -> str | None:
    """Convert a DateTimeSelector value (local, naive) to a UTC ISO string."""
    if not value:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        raise vol.Invalid("invalid_since")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return floor_hour(parsed).isoformat()


def _since_label(value: str | None) -> str:
    if value is None:
        return "start"
    return dt_util.as_local(dt_util.parse_datetime(value)).strftime("%Y-%m-%d %H:%M")


def _sort(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda item: (item.get(CONF_SINCE) is not None, item.get(CONF_SINCE) or ""),
    )


def _price_fields(hass: HomeAssistant) -> dict[Any, Any]:
    currency = hass.config.currency
    own_entities = [
        entry.entity_id
        for entry in er.async_get(hass).entities.values()
        if entry.platform == DOMAIN
    ]
    return {
        vol.Optional(CONF_PRICE): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0,
                step="any",
                mode=selector.NumberSelectorMode.BOX,
                unit_of_measurement=f"{currency}/kWh",
            )
        ),
        # The list shows only sensors whose unit is a price per energy in the
        # currency of Home Assistant. The flow checks the sensor again.
        vol.Optional(CONF_PRICE_ENTITY): selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=selector.EntityFilterSelectorConfig(
                    domain="sensor", unit_of_measurement=price_units(currency)
                ),
                # The price sensor of Better Energy Meter itself is no input.
                exclude_entities=own_entities,
            )
        ),
        # Empty = factor from the unit of the price sensor.
        vol.Optional(CONF_FACTOR): selector.NumberSelector(
            selector.NumberSelectorConfig(step="any", mode=selector.NumberSelectorMode.BOX)
        ),
    }


async def _async_price_item(
    hass: HomeAssistant, user_input: dict[str, Any], since: str | None
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Build a checked price period, or return the errors."""
    has_price = user_input.get(CONF_PRICE) is not None
    entity_id = user_input.get(CONF_PRICE_ENTITY)
    if has_price == bool(entity_id):
        return None, {"base": "price_choice"}
    if has_price:
        return {CONF_SINCE: since, CONF_PRICE: float(user_input[CONF_PRICE])}, {}
    given = user_input.get(CONF_FACTOR)
    factor, error = await async_check_price_entity(
        hass, entity_id, None if given is None else float(given)
    )
    if error is not None:
        field = CONF_FACTOR if error == "factor_invalid" else CONF_PRICE_ENTITY
        return None, {field: error}
    return {CONF_SINCE: since, CONF_ENTITY_ID: entity_id, CONF_FACTOR: factor}, {}


class BetterEnergyMeterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a chain with its first source and first price."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the first step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                since = _since_to_storage(user_input.get(CONF_SINCE))
            except vol.Invalid:
                errors[CONF_SINCE] = "invalid_since"
                since = None
            if not str(user_input.get(CONF_NAME, "")).strip():
                errors[CONF_NAME] = "name_required"
            if error := await async_check_statistic(self.hass, user_input.get(CONF_STATISTIC_ID)):
                errors[CONF_STATISTIC_ID] = error
            price, price_errors = await _async_price_item(self.hass, user_input, None)
            errors.update(price_errors)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip(),
                    data={},
                    options={
                        CONF_SOURCES: [
                            {
                                CONF_SINCE: since,
                                CONF_STATISTIC_ID: user_input[CONF_STATISTIC_ID],
                            }
                        ],
                        CONF_PRICES: [price],
                    },
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Grid import"): str,
                # Optional on purpose: the frontend cannot prefill a required
                # statistic selector and then shows an empty form. The flow
                # checks the value itself ("statistic_required").
                vol.Optional(CONF_STATISTIC_ID): selector.StatisticSelector(),
                vol.Optional(CONF_SINCE): selector.DateTimeSelector(),
                **_price_fields(self.hass),
            }
        )
        if user_input is not None:
            # Show the user's input again after an error.
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={"currency": self.hass.config.currency},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return BetterEnergyMeterOptionsFlow()


class BetterEnergyMeterOptionsFlow(OptionsFlow):
    """Add or remove sources and price periods."""

    def _current(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        options = self.config_entry.options
        return list(options.get(CONF_SOURCES, [])), list(options.get(CONF_PRICES, []))

    def _save(
        self, sources: list[dict[str, Any]], prices: list[dict[str, Any]]
    ) -> ConfigFlowResult:
        return self.async_create_entry(
            data={
                **self.config_entry.options,
                CONF_SOURCES: _sort(sources),
                CONF_PRICES: _sort(prices),
            }
        )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["add_source", "remove_source", "add_price", "remove_price", "settings"],
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change general settings."""
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(
                data={**options, CONF_KEEP_HISTORY: bool(user_input[CONF_KEEP_HISTORY])}
            )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_KEEP_HISTORY,
                    default=options.get(CONF_KEEP_HISTORY, DEFAULT_KEEP_HISTORY),
                ): selector.BooleanSelector()
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    async def async_step_add_source(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a meter source from a point in time."""
        errors: dict[str, str] = {}
        sources, prices = self._current()
        if user_input is not None:
            try:
                since = _since_to_storage(user_input[CONF_SINCE])
            except vol.Invalid:
                errors[CONF_SINCE] = "invalid_since"
            else:
                if error := await async_check_statistic(
                    self.hass, user_input.get(CONF_STATISTIC_ID)
                ):
                    errors[CONF_STATISTIC_ID] = error
                elif any(item.get(CONF_SINCE) == since for item in sources):
                    errors[CONF_SINCE] = "since_exists"
                else:
                    sources.append(
                        {
                            CONF_SINCE: since,
                            CONF_STATISTIC_ID: user_input[CONF_STATISTIC_ID],
                        }
                    )
                    return self._save(sources, prices)
        schema = vol.Schema(
            {
                vol.Required(CONF_SINCE): selector.DateTimeSelector(),
                # Optional on purpose, see async_step_user.
                vol.Optional(CONF_STATISTIC_ID): selector.StatisticSelector(),
            }
        )
        if user_input is not None:
            # Show the user's input again after an error.
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="add_source", data_schema=schema, errors=errors)

    async def async_step_remove_source(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove meter sources."""
        errors: dict[str, str] = {}
        sources, prices = self._current()
        if user_input is not None:
            remove = {int(index) for index in user_input.get(CONF_ITEMS, [])}
            kept = [item for index, item in enumerate(sources) if index not in remove]
            if not kept:
                errors["base"] = "keep_one_source"
            else:
                return self._save(kept, prices)
        options = [
            selector.SelectOptionDict(
                value=str(index),
                label=f"{_since_label(item.get(CONF_SINCE))} → {item[CONF_STATISTIC_ID]}",
            )
            for index, item in enumerate(sources)
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_ITEMS): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True)
                )
            }
        )
        return self.async_show_form(step_id="remove_source", data_schema=schema, errors=errors)

    async def async_step_add_price(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a price period from a point in time."""
        errors: dict[str, str] = {}
        sources, prices = self._current()
        if user_input is not None:
            try:
                since = _since_to_storage(user_input[CONF_SINCE])
            except vol.Invalid:
                errors[CONF_SINCE] = "invalid_since"
            else:
                item, price_errors = await _async_price_item(self.hass, user_input, since)
                if price_errors:
                    errors.update(price_errors)
                elif any(existing.get(CONF_SINCE) == since for existing in prices):
                    errors[CONF_SINCE] = "since_exists"
                else:
                    prices.append(item)
                    return self._save(sources, prices)
        currency = self.hass.config.currency
        schema = vol.Schema(
            {vol.Required(CONF_SINCE): selector.DateTimeSelector(), **_price_fields(self.hass)}
        )
        if user_input is not None:
            # Show the user's input again after an error.
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="add_price",
            data_schema=schema,
            errors=errors,
            description_placeholders={"currency": currency},
        )

    async def async_step_remove_price(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove price periods."""
        errors: dict[str, str] = {}
        sources, prices = self._current()
        if user_input is not None:
            remove = {int(index) for index in user_input.get(CONF_ITEMS, [])}
            kept = [item for index, item in enumerate(prices) if index not in remove]
            if not kept:
                errors["base"] = "keep_one_price"
            else:
                return self._save(sources, kept)

        def label(item: dict[str, Any]) -> str:
            if item.get(CONF_PRICE) is not None:
                what = f"{item[CONF_PRICE]}"
            else:
                factor = item.get(CONF_FACTOR, 1.0)
                what = item[CONF_ENTITY_ID] + (f" × {factor}" if factor != 1.0 else "")
            return f"{_since_label(item.get(CONF_SINCE))} → {what}"

        options = [
            selector.SelectOptionDict(value=str(index), label=label(item))
            for index, item in enumerate(prices)
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_ITEMS): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True)
                )
            }
        )
        return self.async_show_form(step_id="remove_price", data_schema=schema, errors=errors)
