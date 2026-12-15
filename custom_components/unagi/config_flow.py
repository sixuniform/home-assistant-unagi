"""Config flow for Unagi and RECO forecast sources."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    AREAS,
    CONF_AREA,
    CONF_SOURCE,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_AREA,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
    RECO_AREAS,
    SOURCE_OPTIONS,
    SOURCE_RECO_V3,
    SOURCE_UNAGI,
    UPDATE_INTERVAL_OPTIONS,
)


class UnagiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Set up either the Unagi or RECO forecast feed."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the data source."""
        if user_input is not None:
            selected_source = user_input[CONF_SOURCE]
            if selected_source == SOURCE_UNAGI:
                return await self.async_step_unagi()
            if selected_source == SOURCE_RECO_V3:
                return await self.async_step_reco_v3()

        schema = vol.Schema(
            {
                vol.Required(CONF_SOURCE, default=SOURCE_UNAGI): SelectSelector(
                    SelectSelectorConfig(
                        options=SOURCE_OPTIONS,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_unagi(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure an Unagi area and polling interval."""
        if user_input is not None:
            area = user_input[CONF_AREA]
            # Preserve the 0.1.0 unique ID so existing Unagi entity IDs remain stable.
            await self.async_set_unique_id(area)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Unagi {area}",
                data={
                    CONF_SOURCE: SOURCE_UNAGI,
                    CONF_AREA: area,
                    CONF_UPDATE_INTERVAL_HOURS: user_input[
                        CONF_UPDATE_INTERVAL_HOURS
                    ],
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_AREA, default=DEFAULT_AREA): vol.In(AREAS),
                vol.Required(
                    CONF_UPDATE_INTERVAL_HOURS,
                    default=DEFAULT_UPDATE_INTERVAL_HOURS,
                ): vol.In(UPDATE_INTERVAL_OPTIONS),
            }
        )
        return self.async_show_form(step_id="unagi", data_schema=schema)

    async def async_step_reco_v3(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure RECO v3 and its source-declared bidding area."""
        if user_input is not None:
            area = user_input[CONF_AREA]
            await self.async_set_unique_id(SOURCE_RECO_V3)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"RECO v3 {area}",
                data={
                    CONF_SOURCE: SOURCE_RECO_V3,
                    CONF_AREA: area,
                    CONF_UPDATE_INTERVAL_HOURS: user_input[
                        CONF_UPDATE_INTERVAL_HOURS
                    ],
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_AREA, default="SE3"): vol.In(RECO_AREAS),
                vol.Required(
                    CONF_UPDATE_INTERVAL_HOURS,
                    default=DEFAULT_UPDATE_INTERVAL_HOURS,
                ): vol.In(UPDATE_INTERVAL_OPTIONS),
            }
        )
        return self.async_show_form(step_id="reco_v3", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow."""
        return UnagiOptionsFlow()


class UnagiOptionsFlow(OptionsFlowWithReload):
    """Allow changing the low-frequency network polling interval."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage integration options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current = int(
            self.config_entry.options.get(
                CONF_UPDATE_INTERVAL_HOURS,
                self.config_entry.data.get(
                    CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                ),
            )
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_INTERVAL_HOURS,
                    default=current,
                ): vol.In(UPDATE_INTERVAL_OPTIONS)
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
