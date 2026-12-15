"""Diagnostics support for the forecast integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_AREA,
    CONF_SOURCE,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    SOURCE_UNAGI,
)
from .coordinator import UnagiDataUpdateCoordinator


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return compact diagnostics without duplicating forecast point arrays."""
    coordinator: UnagiDataUpdateCoordinator = entry.runtime_data
    data = coordinator.data or {}

    days = [
        {
            "date": day.get("date"),
            "horizon_days": day.get("horizon_days"),
            "kind": day.get("kind"),
            "period_count": len(day.get("hours", [])),
            "resolution_minutes": day.get("resolution_minutes"),
            "daily_avg": day.get("daily_avg"),
        }
        for day in data.get("days", [])
    ]

    return {
        "config": {
            "source": entry.data.get(CONF_SOURCE, SOURCE_UNAGI),
            "area_label": entry.data.get(CONF_AREA),
            "update_interval_hours": entry.options.get(
                CONF_UPDATE_INTERVAL_HOURS,
                entry.data.get(
                    CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                ),
            ),
        },
        "feed": {
            "source": data.get("source"),
            "source_name": data.get("source_name"),
            "generated_at": data.get("generated_at"),
            "region": data.get("region"),
            "region_declared_by_source": data.get("region_declared_by_source"),
            "unit_declared_by_source": data.get("unit_declared_by_source"),
            "currency_declared_by_source": data.get("currency_declared_by_source"),
            "price_basis": data.get("price_basis"),
            "timezone": data.get("timezone"),
            "resolution": data.get("resolution"),
            "model": data.get("model"),
            "model_version": data.get("model_version"),
            "run_kind": data.get("run_kind"),
            "run_issued_at": data.get("run_issued_at"),
            "run_point_count": data.get("run_point_count"),
            "has_current_run": data.get("has_current_run"),
            "forecast_start": data.get("forecast_start"),
            "forecast_end": data.get("forecast_end"),
            "available_models": data.get("available_models"),
            "archive_run_count": data.get("archive_run_count"),
            "feed_schema": data.get("feed_schema"),
            "feed_source": data.get("feed_source"),
            "price_description": data.get("price_description"),
            "range_utc": data.get("range_utc"),
            "approved_for_control": data.get("approved_for_control"),
            "days": days,
            "accuracy_available": data.get("accuracy") is not None,
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": (
                str(coordinator.last_exception)
                if coordinator.last_exception is not None
                else None
            ),
        },
    }
