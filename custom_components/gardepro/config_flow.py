"""Config flow for GardePro."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    CountrySelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import GardeProAuthError, GardeProClient, GardeProError
from .const import BOOTSTRAP_URL, CONF_BASE_URL, CONF_COUNTRY, CONF_USER_ID, DOMAIN

_LOGGER = logging.getLogger(__name__)
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class GardeProConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle login."""

    VERSION = 1

    async def _login(
        self, email: str, password: str, country_code: str
    ) -> tuple[dict[str, Any] | None, dict[str, str]]:
        client = GardeProClient(async_get_clientsession(self.hass), BOOTSTRAP_URL)
        try:
            if (country := (await client.countries()).get(country_code)) is None:
                return None, {CONF_COUNTRY: "unsupported_country"}
            await client.login(email, password, country)
        except GardeProAuthError:
            return None, {"base": "invalid_auth"}
        except GardeProError as err:
            _LOGGER.warning("GardePro login failed: %s", err)
            return None, {"base": "cannot_connect"}
        return {
            CONF_EMAIL: email,
            CONF_PASSWORD: password,
            CONF_COUNTRY: country_code,
            CONF_BASE_URL: client.base_url,
            CONF_TOKEN: client.token,
            CONF_USER_ID: client.user_id,
        }, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the GardePro Mobile login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            data, errors = await self._login(
                email, user_input[CONF_PASSWORD], user_input[CONF_COUNTRY]
            )
            if data:
                await self.async_set_unique_id(data[CONF_USER_ID])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=email, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): PASSWORD,
                vol.Required(CONF_COUNTRY, default=self.hass.config.country or "US"): (
                    CountrySelector()
                ),
            }
        )
        suggested = {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data, errors = await self._login(
                entry.data[CONF_EMAIL], user_input[CONF_PASSWORD], entry.data[CONF_COUNTRY]
            )
            if data:
                await self.async_set_unique_id(data[CONF_USER_ID])
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
