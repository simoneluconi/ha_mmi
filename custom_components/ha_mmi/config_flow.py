"""Config and options flow for MMI Bridge."""

from __future__ import annotations

from ipaddress import ip_address
import re
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import (
    CONF_CAR_ID,
    CONF_CAR_TOKEN,
    CONF_INTERVAL,
    CONF_REGENERATE_TOKEN,
    CONF_TUNNEL_BIND,
    CONF_TUNNEL_IDLE,
    CONF_TUNNEL_PORT,
    DEFAULT_CAR_ID,
    DEFAULT_INTERVAL,
    DEFAULT_NAME,
    DEFAULT_TUNNEL_BIND,
    DEFAULT_TUNNEL_IDLE,
    DEFAULT_TUNNEL_PORT,
    DOMAIN,
    MAX_INTERVAL,
    MIN_INTERVAL,
    PUSH_URL,
)

CAR_ID_RE = re.compile(r"^[a-z0-9_\-]{1,32}$")


def new_token() -> str:
    """Generate a car token."""
    return secrets.token_urlsafe(32)


def push_url(hass: HomeAssistant) -> str:
    """Best guess of the URL the car must use."""
    try:
        base = get_url(hass, prefer_external=True, allow_internal=True)
    except NoURLAvailableError:
        base = "https://<your-home-assistant>"
    return f"{base.rstrip('/')}{PUSH_URL}"


class AudiMmiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create one entry per car."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise."""
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return AudiMmiOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the car name and id."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip() or DEFAULT_NAME
            car_id = user_input[CONF_CAR_ID].strip().lower()
            if not CAR_ID_RE.match(car_id):
                errors[CONF_CAR_ID] = "invalid_car_id"
            else:
                await self.async_set_unique_id(car_id)
                self._abort_if_unique_id_configured()
                self._data = {
                    CONF_NAME: name,
                    CONF_CAR_ID: car_id,
                    CONF_CAR_TOKEN: new_token(),
                }
                return await self.async_step_token()

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
                vol.Required(CONF_CAR_ID, default=DEFAULT_CAR_ID): str,
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the generated token; the entry is created on submit."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._data[CONF_NAME],
                data=self._data,
                options={
                    CONF_INTERVAL: DEFAULT_INTERVAL,
                    CONF_TUNNEL_BIND: DEFAULT_TUNNEL_BIND,
                    CONF_TUNNEL_PORT: DEFAULT_TUNNEL_PORT,
                    CONF_TUNNEL_IDLE: DEFAULT_TUNNEL_IDLE,
                },
            )
        return self.async_show_form(
            step_id="token",
            data_schema=vol.Schema({}),
            description_placeholders={
                "car_token": self._data[CONF_CAR_TOKEN],
                "car_id": self._data[CONF_CAR_ID],
                "push_url": push_url(self.hass),
            },
        )


class AudiMmiOptionsFlow(OptionsFlow):
    """Push interval, show or regenerate the car token."""

    def __init__(self) -> None:
        """Initialise."""
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Main options form; it also shows the current token."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            bind = str(user_input[CONF_TUNNEL_BIND]).strip()
            try:
                ip_address(bind)
            except ValueError:
                errors[CONF_TUNNEL_BIND] = "invalid_bind"
        if user_input is not None and not errors:
            self._options = {
                **entry.options,
                CONF_INTERVAL: int(user_input[CONF_INTERVAL]),
                CONF_TUNNEL_BIND: bind,
                CONF_TUNNEL_PORT: int(user_input[CONF_TUNNEL_PORT]),
                CONF_TUNNEL_IDLE: int(user_input[CONF_TUNNEL_IDLE]),
            }
            if user_input.get(CONF_REGENERATE_TOKEN):
                # Applied at once: the old token stops working immediately.
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_CAR_TOKEN: new_token()},
                    options=self._options,
                )
                return await self.async_step_new_token()
            return self.async_create_entry(data=self._options)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_INTERVAL,
                    default=entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=MIN_INTERVAL,
                        max=MAX_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_TUNNEL_BIND,
                    default=entry.options.get(CONF_TUNNEL_BIND, DEFAULT_TUNNEL_BIND),
                ): str,
                vol.Required(
                    CONF_TUNNEL_PORT,
                    default=entry.options.get(CONF_TUNNEL_PORT, DEFAULT_TUNNEL_PORT),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_TUNNEL_IDLE,
                    default=entry.options.get(CONF_TUNNEL_IDLE, DEFAULT_TUNNEL_IDLE),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=240,
                        step=1,
                        unit_of_measurement="min",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(CONF_REGENERATE_TOKEN, default=False): bool,
            }
        )
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "car_token": entry.data[CONF_CAR_TOKEN],
                "car_id": entry.data[CONF_CAR_ID],
                "push_url": push_url(self.hass),
            },
        )

    async def async_step_new_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the regenerated token."""
        if user_input is not None:
            return self.async_create_entry(data=self._options)
        return self.async_show_form(
            step_id="new_token",
            data_schema=vol.Schema({}),
            description_placeholders={
                "car_token": self.config_entry.data[CONF_CAR_TOKEN],
                "car_id": self.config_entry.data[CONF_CAR_ID],
            },
        )
