"""DataUpdateCoordinator for the configured electricity forecast source."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import UnagiApiClient, UnagiApiError
from .const import (
    CONF_AREA,
    CONF_SOURCE,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_AREA,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    SOURCE_RECO_V3,
    SOURCE_UNAGI,
)
from .reco_api import RecoApiClient

_LOGGER = logging.getLogger(__name__)


class UnagiDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinate one low-frequency request per configured source entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.source: str = entry.data.get(CONF_SOURCE, SOURCE_UNAGI)
        self.area: str = entry.data.get(CONF_AREA, DEFAULT_AREA)
        interval_hours = int(
            entry.options.get(
                CONF_UPDATE_INTERVAL_HOURS,
                entry.data.get(
                    CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                ),
            )
        )

        session = async_get_clientsession(hass)
        if self.source == SOURCE_RECO_V3:
            self.api = RecoApiClient(session, self.area)
            source_name = "RECO v3"
        else:
            self.source = SOURCE_UNAGI
            self.api = UnagiApiClient(session, self.area)
            source_name = "Unagi"

        self.source_name = source_name
        super().__init__(
            hass,
            _LOGGER,
            name=f"{source_name} {self.area}",
            config_entry=entry,
            update_interval=timedelta(hours=interval_hours),
            always_update=False,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the latest CDN-cached forecast document."""
        try:
            return await self.api.async_get_forecast()
        except UnagiApiError as err:
            raise UpdateFailed(
                f"Error fetching {self.source_name} {self.area}: {err}"
            ) from err
