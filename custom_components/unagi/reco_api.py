"""Client and normalizer for the RECO Elprisprognos v3 archive."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
import math
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientResponseError, ClientSession

from .api import UnagiApiConnectionError, UnagiApiDataError
from .const import API_TIMEOUT_SECONDS, RECO_API_URL, SOURCE_TIME_ZONE

_SOURCE_TZ = ZoneInfo(SOURCE_TIME_ZONE)
_UTC = timezone.utc


def _epoch_ms(value: Any, field: str) -> int:
    """Validate a Unix timestamp in milliseconds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnagiApiDataError(
            f"RECO {field} must be a Unix millisecond timestamp"
        )
    if not math.isfinite(float(value)):
        raise UnagiApiDataError(f"RECO {field} must be finite")
    timestamp = int(value)
    if not 100_000_000_000 <= timestamp <= 253_402_300_799_999:
        raise UnagiApiDataError(f"RECO {field} is outside the supported range")
    return timestamp


def _price(value: Any, field: str) -> float:
    """Validate a finite price value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnagiApiDataError(f"RECO {field} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise UnagiApiDataError(f"RECO {field} must be finite")
    return result


def _local_datetime(timestamp_ms: int) -> datetime:
    """Convert a millisecond timestamp to Stockholm local time."""
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=_UTC).astimezone(
        _SOURCE_TZ
    )


def _iso_pair(timestamp_ms: int, minutes: int) -> tuple[str, str, datetime]:
    """Return local ISO start/end values and the start datetime."""
    start = _local_datetime(timestamp_ms)
    end = _local_datetime(timestamp_ms + minutes * 60_000)
    return start.isoformat(), end.isoformat(), start


def _infer_resolution(timestamps: list[int]) -> int:
    """Infer the most common interval between source price timestamps."""
    ordered = sorted(set(timestamps))
    differences = [
        (right - left) // 60_000
        for left, right in zip(ordered, ordered[1:])
        if right > left and (right - left) % 60_000 == 0
    ]
    if not differences:
        return 15
    minutes, _count = Counter(differences).most_common(1)[0]
    if minutes <= 0 or minutes > 60:
        raise UnagiApiDataError(
            f"Unsupported RECO prices resolution: {minutes} minutes"
        )
    return minutes


def _parse_pair_list(raw: Any, field: str) -> list[tuple[int, float]]:
    """Parse [[epoch_ms, value], ...] arrays, skipping malformed individual rows."""
    if not isinstance(raw, list):
        raise UnagiApiDataError(f"RECO archive is missing {field}[]")

    parsed: dict[int, float] = {}
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        try:
            timestamp = _epoch_ms(row[0], f"{field} timestamp")
            value = _price(row[1], f"{field} price")
        except UnagiApiDataError:
            continue
        parsed[timestamp] = value

    if not parsed:
        raise UnagiApiDataError(f"RECO {field} contains no valid price points")
    return sorted(parsed.items())


def _expected_period_count(day: date, resolution_minutes: int) -> int:
    """Return the number of intervals in a Stockholm local calendar day."""
    day_start = datetime.combine(day, time.min, tzinfo=_SOURCE_TZ)
    next_start = datetime.combine(
        day + timedelta(days=1), time.min, tzinfo=_SOURCE_TZ
    )
    elapsed_seconds = (
        next_start.astimezone(timezone.utc)
        - day_start.astimezone(timezone.utc)
    ).total_seconds()
    return int(elapsed_seconds // (resolution_minutes * 60))


class RecoApiClient:
    """Fetch RECO's archive and expose the latest v3 prediction in a common schema."""

    def __init__(self, session: ClientSession, area_label: str) -> None:
        self._session = session
        self._area_label = area_label.upper()

    async def async_get_forecast(self) -> dict[str, Any]:
        """Fetch and normalize the archive."""
        try:
            async with asyncio.timeout(API_TIMEOUT_SECONDS):
                async with self._session.get(
                    RECO_API_URL,
                    headers={"Accept": "application/json"},
                ) as response:
                    response.raise_for_status()
                    payload = await response.json(content_type=None)
        except (TimeoutError, ClientResponseError, ClientError) as err:
            raise UnagiApiConnectionError(str(err)) from err
        except ValueError as err:
            raise UnagiApiDataError("RECO returned invalid JSON") from err

        return self.parse_archive(payload, self._area_label)

    @staticmethod
    def parse_archive(
        payload: Any,
        area_label: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Convert RECO's archive layout into the common day/hour schema.

        The archive does not carry an area, currency, unit, tax-basis or confidence
        metadata field. ``area_label`` is therefore descriptive configuration only.
        """
        if not isinstance(payload, dict):
            raise UnagiApiDataError("RECO response is not a JSON object")

        raw_prices = _parse_pair_list(payload.get("prices"), "prices")
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            raise UnagiApiDataError("RECO archive is missing runs[]")

        now_local = (now or datetime.now(_UTC)).astimezone(_SOURCE_TZ)
        now_ms = int(now_local.timestamp() * 1000)
        today = now_local.date()

        # The archive has both model="v3" and model="market". This integration
        # deliberately uses model="v3", as requested, and does not substitute market.
        available_models = sorted(
            {
                str(run.get("model"))
                for run in raw_runs
                if isinstance(run, dict) and run.get("model") is not None
            }
        )

        candidates: list[
            tuple[int, dict[str, Any], list[tuple[int, float]]]
        ] = []
        for run in raw_runs:
            if not isinstance(run, dict) or run.get("model") != "v3":
                continue
            try:
                issued_at = _epoch_ms(run.get("issued_at"), "runs[].issued_at")
                points = _parse_pair_list(run.get("points"), "runs[].points")
            except UnagiApiDataError:
                continue

            run_resolution = run.get("resolution_minutes")
            if (
                isinstance(run_resolution, bool)
                or not isinstance(run_resolution, (int, float))
                or int(run_resolution) <= 0
            ):
                run_resolution = 15
            interval_ms = int(run_resolution) * 60_000

            # Do not choose a run generated in the future or one with no remaining
            # forecast periods. The latest valid v3 run is preferred by issue time.
            if issued_at > now_ms + 5 * 60_000:
                continue
            if not any(
                timestamp + interval_ms > now_ms for timestamp, _ in points
            ):
                continue
            candidates.append((issued_at, run, points))

        # prices[] is a continuous 15-minute reference-price timeline. Keep only
        # today and future dates in the sensor's compatibility attributes.
        price_timestamps = [timestamp for timestamp, _ in raw_prices]
        price_resolution = _infer_resolution(price_timestamps)

        if candidates:
            issued_at_ms, selected_run, run_points = max(
                candidates, key=lambda candidate: candidate[0]
            )
            resolution_minutes = selected_run.get("resolution_minutes")
            if (
                isinstance(resolution_minutes, bool)
                or not isinstance(resolution_minutes, (int, float))
                or int(resolution_minutes) <= 0
                or int(resolution_minutes) > 60
            ):
                resolution_minutes = _infer_resolution(
                    [timestamp for timestamp, _ in run_points]
                )
            resolution_minutes = int(resolution_minutes)
            issued_at_dt = _local_datetime(issued_at_ms)
        else:
            # Keep today's source price series available if an archive refresh
            # temporarily contains no still-valid V3 run.
            issued_at_ms = None
            selected_run = {}
            run_points = []
            resolution_minutes = price_resolution
            issued_at_dt = now_local

        days_by_date: dict[str, dict[str, Any]] = {}
        price_days: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for timestamp, value in raw_prices:
            start_iso, end_iso, start_dt = _iso_pair(
                timestamp, price_resolution
            )
            if start_dt.date() < today:
                continue
            price_days[start_dt.date().isoformat()].append(
                {
                    "start": start_iso,
                    "end": end_iso,
                    "value": value,
                    "forecast": None,
                    "low": None,
                    "high": None,
                }
            )

        for date_key, slots in price_days.items():
            slots.sort(
                key=lambda slot: datetime.fromisoformat(
                    slot["start"]
                ).timestamp()
            )
            values = [slot["value"] for slot in slots]
            days_by_date[date_key] = {
                "date": date_key,
                "kind": "actual",
                "horizon_days": 0,
                "resolution_minutes": price_resolution,
                "hours": slots,
                "daily_avg": sum(values) / len(values),
                "cheapest_hours": [],
                "source_field": "prices",
            }

        forecast_days: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for timestamp, value in run_points:
            start_iso, end_iso, start_dt = _iso_pair(
                timestamp, resolution_minutes
            )
            date_key = start_dt.date().isoformat()
            if start_dt.date() < today:
                continue

            forecast_days[date_key].append(
                {
                    "start": start_iso,
                    "end": end_iso,
                    "value": value,
                    "forecast": value,
                    "low": None,
                    "high": None,
                    "model": "v3",
                    "model_version": selected_run.get("version"),
                }
            )

        for date_key, slots in forecast_days.items():
            slots.sort(
                key=lambda slot: datetime.fromisoformat(
                    slot["start"]
                ).timestamp()
            )
            existing = days_by_date.get(date_key)

            # Prefer a complete reference-price day over the prediction run.
            # If reference prices are partial, merge only missing periods and mark
            # the date "mixed" so tomorrow_valid cannot mistake it for confirmed.
            if existing and existing.get("kind") == "actual":
                day_obj = date.fromisoformat(date_key)
                expected = _expected_period_count(
                    day_obj, int(existing["resolution_minutes"])
                )
                if len(existing["hours"]) >= expected:
                    continue

                existing_starts = {slot["start"] for slot in existing["hours"]}
                existing["hours"].extend(
                    slot
                    for slot in slots
                    if slot["start"] not in existing_starts
                )
                existing["hours"].sort(
                    key=lambda slot: datetime.fromisoformat(
                        slot["start"]
                    ).timestamp()
                )
                existing["kind"] = "mixed"
                existing["horizon_days"] = max(
                    0, (day_obj - issued_at_dt.date()).days
                )
                existing["source_field"] = "prices+v3"
                values = [slot["value"] for slot in existing["hours"]]
                existing["daily_avg"] = (
                    sum(values) / len(values) if values else None
                )
                continue

            day_obj = date.fromisoformat(date_key)
            values = [slot["value"] for slot in slots]
            days_by_date[date_key] = {
                "date": date_key,
                "kind": "forecast",
                "horizon_days": max(0, (day_obj - issued_at_dt.date()).days),
                "resolution_minutes": resolution_minutes,
                "hours": slots,
                "daily_avg": sum(values) / len(values) if values else None,
                "cheapest_hours": [],
                "source_field": "runs[].points",
            }

        days = sorted(days_by_date.values(), key=lambda day: day["date"])
        for day in days:
            day["hours"].sort(
                key=lambda slot: datetime.fromisoformat(
                    slot["start"]
                ).timestamp()
            )

        run_source = selected_run.get("source")
        run_kind = selected_run.get("kind")
        run_issued_at = (
            issued_at_dt.isoformat() if issued_at_ms is not None else None
        )
        run_version = selected_run.get("version")
        has_current_run = bool(run_points)

        return {
            "source": "reco_v3",
            "source_name": "RECO Elprisprognos v3",
            "area": area_label.upper(),
            "region": area_label.upper(),
            "region_source": "user_configured_label_only",
            "region_declared_by_source": False,
            "currency": "SEK",
            "unit": "kWh",
            "price_basis": (
                "Not declared in the RECO archive. Values are passed through "
                "unchanged; SEK/kWh is the integration display assumption."
            ),
            "unit_declared_by_source": False,
            "currency_declared_by_source": False,
            "timezone": SOURCE_TIME_ZONE,
            "resolution": f"PT{resolution_minutes}M",
            "resolution_minutes": resolution_minutes,
            "prices_resolution_minutes": price_resolution,
            "generated_at": run_issued_at,
            "schema_version": None,
            "accuracy": None,
            "days": days,
            "model": "v3",
            "model_version": run_version,
            "run_kind": run_kind,
            "run_source": run_source,
            "run_issued_at": run_issued_at,
            "run_issued_at_ms": issued_at_ms,
            "run_point_count": len(run_points),
            "has_current_run": has_current_run,
            "available_models": available_models,
            "archive_run_count": len(raw_runs),
            "forecast_start": (
                _local_datetime(run_points[0][0]).isoformat()
                if run_points
                else None
            ),
            "forecast_end": (
                _local_datetime(
                    run_points[-1][0] + resolution_minutes * 60_000
                ).isoformat()
                if run_points
                else None
            ),
            "source_data_notes": (
                "The archive does not declare bidding area, currency, tax basis "
                "or confidence bounds. The configured area is only an entity "
                "label. The model='market' runs are not used; the latest "
                "model='v3' run is used."
                if has_current_run
                else
                "The archive does not declare bidding area, currency, tax basis "
                "or confidence bounds. The configured area is only an entity "
                "label. No current/future model='v3' run was available; only "
                "the prices[] series is exposed until a new V3 run appears."
            ),
        }
