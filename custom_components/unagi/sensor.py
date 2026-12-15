"""Sensor platform for Unagi and RECO price forecasts."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from statistics import mean, median
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ACCURACY,
    ATTR_FORECAST_DATA,
    DOMAIN,
    SOURCE_RECO_V3,
    SOURCE_TIME_ZONE,
)
from .coordinator import UnagiDataUpdateCoordinator

_SOURCE_TZ = ZoneInfo(SOURCE_TIME_ZONE)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the configured forecast sensor."""
    async_add_entities([UnagiPriceSensor(entry.runtime_data)])


def _as_source_datetime(value: str | datetime) -> datetime:
    """Convert an ISO timestamp or datetime to Europe/Stockholm."""
    if isinstance(value, datetime):
        return value.astimezone(_SOURCE_TZ)
    return datetime.fromisoformat(value).astimezone(_SOURCE_TZ)


def _day_map(data: dict[str, Any]) -> dict[date, dict[str, Any]]:
    """Index source days by their explicit local calendar date."""
    result: dict[date, dict[str, Any]] = {}
    for item in data.get("days", []):
        try:
            result[date.fromisoformat(item["date"])] = item
        except (KeyError, TypeError, ValueError):
            continue
    return result


def _compat_raw(day: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return Nordpool-compatible start/end/value dictionaries."""
    if not day:
        return []
    result: list[dict[str, Any]] = []
    for slot in day.get("hours", []):
        try:
            result.append(
                {
                    "start": _as_source_datetime(slot["start"]),
                    "end": _as_source_datetime(slot["end"]),
                    "value": float(slot["value"]),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    result.sort(key=lambda item: item["start"].timestamp())
    return result


def _values(day: dict[str, Any] | None) -> list[float]:
    """Return a simple ordered numeric price array."""
    return [item["value"] for item in _compat_raw(day)]


def _rich_forecast(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten daily data while retaining each provider's metadata."""
    result: list[dict[str, Any]] = []
    for day in data.get("days", []):
        day_date = day.get("date")
        kind = day.get("kind")
        horizon = day.get("horizon_days")
        for slot in day.get("hours", []):
            try:
                result.append(
                    {
                        "date": day_date,
                        "kind": kind,
                        "horizon_days": horizon,
                        "start": _as_source_datetime(slot["start"]),
                        "end": _as_source_datetime(slot["end"]),
                        "value": float(slot["value"]),
                        "forecast": (
                            float(slot["forecast"])
                            if slot.get("forecast") is not None
                            else None
                        ),
                        "low": (
                            float(slot["low"])
                            if slot.get("low") is not None
                            else None
                        ),
                        "high": (
                            float(slot["high"])
                            if slot.get("high") is not None
                            else None
                        ),
                        **(
                            {"model": slot["model"]}
                            if slot.get("model") is not None
                            else {}
                        ),
                        **(
                            {"model_version": slot["model_version"]}
                            if slot.get("model_version") is not None
                            else {}
                        ),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
    result.sort(key=lambda item: item["start"].timestamp())
    return result


def _expected_period_count(day: date, resolution_minutes: int) -> int:
    """Calculate intervals in a local date, accounting for DST changes."""
    start = datetime.combine(day, time.min, tzinfo=_SOURCE_TZ)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=_SOURCE_TZ)
    elapsed_seconds = (
        end.astimezone(timezone.utc) - start.astimezone(timezone.utc)
    ).total_seconds()
    return int(elapsed_seconds // (resolution_minutes * 60))


def _period_mean(
    records: list[dict[str, Any]], start_hour: int, end_hour: int
) -> float | None:
    """Average price intervals whose local start hour falls in [start, end)."""
    values = [
        record["value"]
        for record in records
        if start_hour <= record["start"].hour < end_hour
    ]
    return mean(values) if values else None


class UnagiPriceSensor(CoordinatorEntity[UnagiDataUpdateCoordinator], SensorEntity):
    """Current source price plus a Nordpool-compatible attribute set."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = "SEK/kWh"
    _attr_icon = "mdi:transmission-tower"
    _attr_suggested_display_precision = 4

    # Long arrays are intentionally excluded from Recorder storage.
    _unrecorded_attributes = frozenset(
        {
            "today",
            "tomorrow",
            "raw_today",
            "raw_tomorrow",
            ATTR_FORECAST_DATA,
            ATTR_ACCURACY,
            *(f"day_{offset}" for offset in range(2, 8)),
            *(f"raw_day_{offset}" for offset in range(2, 8)),
            *(f"day_{offset}_cheapest_hours" for offset in range(2, 8)),
        }
    )

    def __init__(self, coordinator: UnagiDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        area = coordinator.area
        if coordinator.source == SOURCE_RECO_V3:
            self._attr_unique_id = f"reco_v3_{area.lower()}"
            self._attr_name = f"RECO v3 {area}"
            identifiers = {(DOMAIN, f"reco_v3_{area}")}
            manufacturer = "RECO Elprisprognos"
            model = "V3 live forecast feed"
            configuration_url = (
                "https://sector7.nu/reco-v3.php"
            )
        else:
            # Keep the 0.1.0 unique ID and device identifier for existing users.
            self._attr_unique_id = f"unagi_{area.lower()}"
            self._attr_name = f"Unagi {area}"
            identifiers = {(DOMAIN, area)}
            manufacturer = "Unagi"
            model = "Public electricity price forecast feed"
            configuration_url = "https://unagieel.net"

        self._attr_device_info = DeviceInfo(
            identifiers=identifiers,
            name=self._attr_name,
            manufacturer=manufacturer,
            model=model,
            configuration_url=configuration_url,
        )
        self._remove_time_listener = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator and local interval-boundary changes."""
        await super().async_added_to_hass()

        # Unagi is hourly; RECO is 15-minute. Advance the sensor state locally
        # on each native interval boundary without making another HTTP request.
        resolution = int(self.coordinator.data.get("resolution_minutes") or 60)
        resolution = min(max(resolution, 1), 60)
        minute_marks = list(range(0, 60, resolution))
        self._remove_time_listener = async_track_time_change(
            self.hass,
            self._handle_local_period_change,
            minute=minute_marks,
            second=1,
        )

    async def async_will_remove_from_hass(self) -> None:
        """Remove the local timer."""
        if self._remove_time_listener is not None:
            self._remove_time_listener()
            self._remove_time_listener = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_local_period_change(self, _now: datetime) -> None:
        """Advance current price from cached data without touching the network."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the price interval covering the current Stockholm time."""
        now = dt_util.now().astimezone(_SOURCE_TZ)
        today = _day_map(self.coordinator.data).get(now.date())
        now_ts = now.timestamp()
        for slot in _compat_raw(today):
            if slot["start"].timestamp() <= now_ts < slot["end"].timestamp():
                return slot["value"]
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose Nordpool-compatible attributes and provider metadata."""
        data = self.coordinator.data
        now = dt_util.now().astimezone(_SOURCE_TZ)
        days = _day_map(data)
        today_date = now.date()
        today_day = days.get(today_date)
        tomorrow_day = days.get(today_date + timedelta(days=1))

        today_raw = _compat_raw(today_day)
        tomorrow_raw = _compat_raw(tomorrow_day)
        today = [record["value"] for record in today_raw]
        tomorrow = [record["value"] for record in tomorrow_raw]
        current = self.native_value

        average = mean(today) if today else None
        minimum = min(today) if today else None
        maximum = max(today) if today else None
        med = median(today) if today else None

        tomorrow_resolution = int(
            (tomorrow_day or {}).get(
                "resolution_minutes",
                data.get("resolution_minutes", 60),
            )
        )
        expected_tomorrow_periods = _expected_period_count(
            today_date + timedelta(days=1), tomorrow_resolution
        )
        tomorrow_valid = bool(
            tomorrow_day
            and tomorrow_day.get("kind") == "actual"
            and len(tomorrow_raw) >= expected_tomorrow_periods
        )

        source_name = data.get(
            "source_name",
            "RECO Elprisprognos v3"
            if coordinator_source_is_reco(self.coordinator.source)
            else "Unagi",
        )
        attribution = (
            "Data: RECO Elprisprognos v3"
            if coordinator_source_is_reco(self.coordinator.source)
            else "Data: Unagi — unagieel.net"
        )

        attrs: dict[str, Any] = {
            # Nordpool-compatible core attributes.
            "average": average,
            "off_peak_1": _period_mean(today_raw, 0, 8),
            "off_peak_2": _period_mean(today_raw, 20, 24),
            "peak": _period_mean(today_raw, 8, 20),
            "min": minimum,
            "max": maximum,
            "mean": med,
            "unit": data.get("unit", "kWh"),
            "currency": data.get("currency", "SEK"),
            "country": "Sweden",
            "region": data.get("region", self.coordinator.area),
            "low_price": (
                current < average
                if current is not None and average is not None
                else None
            ),
            "price_percent_to_average": (
                current / average
                if current is not None and average not in (None, 0)
                else None
            ),
            "today": today,
            "tomorrow": tomorrow,
            "tomorrow_valid": tomorrow_valid,
            "raw_today": today_raw,
            "raw_tomorrow": tomorrow_raw,
            "current_price": current,
            "additional_costs_current_hour": 0.0,
            "price_in_cents": False,
            # Provider metadata.
            "attribution": data.get("attribution", attribution),
            "source": source_name,
            "source_price_basis": data.get("price_basis"),
            "source_resolution": data.get("resolution"),
            "source_resolution_minutes": data.get("resolution_minutes"),
            "source_generated_at": data.get("generated_at"),
            "source_schema_version": data.get("schema_version"),
            "region_source": data.get("region_source"),
            "region_declared_by_source": data.get("region_declared_by_source"),
            "unit_declared_by_source": data.get("unit_declared_by_source"),
            "currency_declared_by_source": data.get("currency_declared_by_source"),
            "source_model": data.get("model"),
            "source_model_version": data.get("model_version"),
            "source_run_kind": data.get("run_kind"),
            "source_run_source": data.get("run_source"),
            "source_run_issued_at": data.get("run_issued_at"),
            "source_run_point_count": data.get("run_point_count"),
            "source_has_current_run": data.get("has_current_run"),
            "source_available_models": data.get("available_models"),
            "source_archive_run_count": data.get("archive_run_count"),
            "source_prices_resolution_minutes": data.get("prices_resolution_minutes"),
            "source_forecast_start": data.get("forecast_start"),
            "source_forecast_end": data.get("forecast_end"),
            "source_feed_schema": data.get("feed_schema"),
            "source_feed_source": data.get("feed_source"),
            "source_price_description": data.get("price_description"),
            "source_range_utc": data.get("range_utc"),
            "source_approved_for_control": data.get("approved_for_control"),
            "source_data_notes": data.get("source_data_notes"),
            ATTR_ACCURACY: data.get("accuracy"),
            ATTR_FORECAST_DATA: _rich_forecast(data),
        }

        # Day +2 through +7 extensions; missing dates are represented by empty arrays.
        for offset in range(2, 8):
            target = today_date + timedelta(days=offset)
            day = days.get(target)
            attrs[f"day_{offset}_date"] = target.isoformat()
            attrs[f"day_{offset}_kind"] = day.get("kind") if day else None
            attrs[f"day_{offset}"] = _values(day)
            attrs[f"raw_day_{offset}"] = _compat_raw(day)
            attrs[f"day_{offset}_daily_avg"] = day.get("daily_avg") if day else None
            attrs[f"day_{offset}_cheapest_hours"] = (
                day.get("cheapest_hours") if day else []
            )

        return attrs


def coordinator_source_is_reco(source: str) -> bool:
    """Return whether the configured provider is RECO."""
    return source == SOURCE_RECO_V3
