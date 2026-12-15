"""Client and normalizer for RECO Elprisprognos v3 feeds.

Supports both the legacy v3-archive.json shape (prices + runs[]) and the
new live PHP shape (prices + reco_v3[] flat point rows).
"""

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
_LIVE_SCHEMA = "reco-elprislabb-live-v1"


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


def _infer_resolution(timestamps: list[int], fallback: int = 15) -> int:
    """Infer the common interval between ordered source timestamps."""
    ordered = sorted(set(timestamps))
    differences = [
        (right - left) // 60_000
        for left, right in zip(ordered, ordered[1:])
        if right > left and (right - left) % 60_000 == 0
    ]
    if not differences:
        return fallback
    minutes, _count = Counter(differences).most_common(1)[0]
    if minutes <= 0 or minutes > 60:
        raise UnagiApiDataError(
            f"Unsupported RECO price resolution: {minutes} minutes"
        )
    return minutes


def _validated_resolution(value: Any, fallback: int) -> int:
    """Return a supported interval in minutes, or the supplied fallback."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    minutes = int(value)
    if minutes <= 0 or minutes > 60 or float(value) != minutes:
        return fallback
    return minutes


def _parse_pair_list(raw: Any, field: str) -> list[tuple[int, float]]:
    """Parse [[epoch_ms, value], ...], skipping malformed individual rows."""
    if not isinstance(raw, list):
        raise UnagiApiDataError(f"RECO response is missing {field}[]")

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
    """Return intervals in a Stockholm local day, accounting for DST."""
    day_start = datetime.combine(day, time.min, tzinfo=_SOURCE_TZ)
    next_start = datetime.combine(
        day + timedelta(days=1), time.min, tzinfo=_SOURCE_TZ
    )
    elapsed_seconds = (
        next_start.astimezone(timezone.utc)
        - day_start.astimezone(timezone.utc)
    ).total_seconds()
    return int(elapsed_seconds // (resolution_minutes * 60))


def _parse_generated_utc(value: Any) -> datetime | None:
    """Parse an ISO timestamp advertised as UTC by the live endpoint."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_UTC)
    return parsed.astimezone(_SOURCE_TZ)


def _combine_price_and_forecast_days(
    raw_prices: list[tuple[int, float]],
    price_resolution: int,
    run_points: list[tuple[int, float]],
    forecast_resolution: int,
    run_issued_at: datetime | None,
    today: date,
    run_version: str | None,
) -> list[dict[str, Any]]:
    """Combine official/reference prices with the selected V3 forecast.

    Complete days from prices[] are authoritative and take precedence over a
    model snapshot. For incomplete days, only missing V3 intervals are merged
    and the day is marked mixed rather than actual.
    """
    days_by_date: dict[str, dict[str, Any]] = {}
    price_days: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for timestamp, value in raw_prices:
        start_iso, end_iso, start_dt = _iso_pair(timestamp, price_resolution)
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
        slots.sort(key=lambda slot: datetime.fromisoformat(slot["start"]).timestamp())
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
        start_iso, end_iso, start_dt = _iso_pair(timestamp, forecast_resolution)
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
                "model_version": run_version,
            }
        )

    for date_key, slots in forecast_days.items():
        slots.sort(key=lambda slot: datetime.fromisoformat(slot["start"]).timestamp())
        existing = days_by_date.get(date_key)

        if existing and existing.get("kind") == "actual":
            day_obj = date.fromisoformat(date_key)
            expected = _expected_period_count(
                day_obj, int(existing["resolution_minutes"])
            )
            if len(existing["hours"]) >= expected:
                continue

            existing_starts = {slot["start"] for slot in existing["hours"]}
            existing["hours"].extend(
                slot for slot in slots if slot["start"] not in existing_starts
            )
            existing["hours"].sort(
                key=lambda slot: datetime.fromisoformat(slot["start"]).timestamp()
            )
            existing["kind"] = "mixed"
            existing["horizon_days"] = max(
                0,
                (day_obj - (run_issued_at.date() if run_issued_at else today)).days,
            )
            existing["source_field"] = "prices+reco_v3"
            values = [slot["value"] for slot in existing["hours"]]
            existing["daily_avg"] = sum(values) / len(values) if values else None
            continue

        day_obj = date.fromisoformat(date_key)
        values = [slot["value"] for slot in slots]
        days_by_date[date_key] = {
            "date": date_key,
            "kind": "forecast",
            "horizon_days": max(
                0,
                (day_obj - (run_issued_at.date() if run_issued_at else today)).days,
            ),
            "resolution_minutes": forecast_resolution,
            "hours": slots,
            "daily_avg": sum(values) / len(values) if values else None,
            "cheapest_hours": [],
            "source_field": "reco_v3",
        }

    days = sorted(days_by_date.values(), key=lambda day: day["date"])
    for day in days:
        day["hours"].sort(
            key=lambda slot: datetime.fromisoformat(slot["start"]).timestamp()
        )
    return days


def _select_live_v3_run(
    raw: Any,
    now_ms: int,
    fallback_resolution: int,
) -> tuple[int | None, list[tuple[int, float]], int, str | None, int]:
    """Select the newest still-relevant V3 snapshot from flat live rows.

    Live row format:
      [period_start_epoch_ms, value, run_issued_epoch_ms, "V3", "version"]

    A timestamp can occur multiple times because the array retains old runs.
    We group by issued_at and choose one newest complete snapshot, avoiding a
    per-period mixture of different model runs.
    """
    if not isinstance(raw, list):
        raise UnagiApiDataError("RECO live response is missing reco_v3[]")

    grouped: dict[int, dict[str, Any]] = {}
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        try:
            timestamp = _epoch_ms(row[0], "reco_v3 timestamp")
            value = _price(row[1], "reco_v3 price")
            issued_at = _epoch_ms(row[2], "reco_v3 issued_at")
        except UnagiApiDataError:
            continue

        model_tag = str(row[3]).strip().upper() if len(row) > 3 and row[3] is not None else "V3"
        if model_tag != "V3":
            continue
        version = str(row[4]) if len(row) > 4 and row[4] is not None else None

        group = grouped.setdefault(
            issued_at,
            {"points": {}, "versions": Counter(), "model_tags": Counter()},
        )
        group["points"][timestamp] = value
        if version:
            group["versions"][version] += 1
        group["model_tags"][model_tag] += 1

    candidates: list[tuple[int, list[tuple[int, float]], int, str | None]] = []
    for issued_at, group in grouped.items():
        points = sorted(group["points"].items())
        resolution = _infer_resolution(
            [timestamp for timestamp, _ in points], fallback_resolution
        )
        if issued_at > now_ms + 5 * 60_000:
            continue
        if not any(timestamp + resolution * 60_000 > now_ms for timestamp, _ in points):
            continue
        version = (
            group["versions"].most_common(1)[0][0]
            if group["versions"]
            else None
        )
        candidates.append((issued_at, points, resolution, version))

    if not candidates:
        return None, [], fallback_resolution, None, len(grouped)

    issued_at, points, resolution, version = max(
        candidates, key=lambda candidate: candidate[0]
    )
    return issued_at, points, resolution, version, len(grouped)


class RecoApiClient:
    """Fetch either RECO's live endpoint or a legacy archive response."""

    def __init__(self, session: ClientSession, area_label: str) -> None:
        self._session = session
        self._area_label = area_label.upper()

    async def async_get_forecast(self) -> dict[str, Any]:
        """Fetch and normalize the current RECO endpoint."""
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
        """Normalize legacy archive or live PHP payload into common day schema."""
        if not isinstance(payload, dict):
            raise UnagiApiDataError("RECO response is not a JSON object")

        now_local = (now or datetime.now(_UTC)).astimezone(_SOURCE_TZ)
        if payload.get("schema") == _LIVE_SCHEMA or "reco_v3" in payload:
            return RecoApiClient._parse_live(payload, area_label, now_local)
        if "runs" in payload:
            return RecoApiClient._parse_legacy(payload, area_label, now_local)
        raise UnagiApiDataError(
            "Unrecognized RECO response: expected live reco_v3[] or legacy runs[]"
        )

    @staticmethod
    def _parse_live(
        payload: dict[str, Any], area_label: str, now_local: datetime
    ) -> dict[str, Any]:
        """Parse reco-elprislabb-live-v1 flat arrays."""
        if payload.get("status") != "OK":
            raise UnagiApiDataError(
                f"RECO live endpoint status is {payload.get('status')!r}"
            )

        zone = payload.get("zone")
        if not isinstance(zone, str) or not zone.strip():
            raise UnagiApiDataError("RECO live response is missing zone")
        zone = zone.strip().upper()
        configured_area = area_label.upper()
        if zone != configured_area:
            raise UnagiApiDataError(
                f"RECO live endpoint serves {zone}, but this integration entry is "
                f"configured for {configured_area}. Select {zone} in the RECO setup."
            )

        raw_prices = _parse_pair_list(payload.get("prices"), "prices")
        price_resolution = _validated_resolution(
            payload.get("resolution_minutes"),
            _infer_resolution([timestamp for timestamp, _ in raw_prices]),
        )

        now_ms = int(now_local.timestamp() * 1000)
        issued_at_ms, run_points, forecast_resolution, run_version, run_count = (
            _select_live_v3_run(
                payload.get("reco_v3"), now_ms, price_resolution
            )
        )
        issued_at_dt = (
            _local_datetime(issued_at_ms) if issued_at_ms is not None else None
        )
        days = _combine_price_and_forecast_days(
            raw_prices,
            price_resolution,
            run_points,
            forecast_resolution,
            issued_at_dt,
            now_local.date(),
            run_version,
        )

        generated_at = _parse_generated_utc(payload.get("generated_utc"))
        unit_text = payload.get("unit")
        unit_text = unit_text.strip() if isinstance(unit_text, str) else None
        price_description = payload.get("price_description")
        price_description = (
            price_description.strip()
            if isinstance(price_description, str)
            else None
        )
        feed_source = payload.get("source")
        feed_source = feed_source.strip() if isinstance(feed_source, str) else None
        approved = payload.get("approvedForControl")
        if not isinstance(approved, bool):
            approved = None

        selected_points = [
            timestamp
            for timestamp, _ in run_points
            if timestamp + forecast_resolution * 60_000 > now_ms
        ]
        available_models = [
            key.removeprefix("reco_")
            for key in payload
            if key.startswith("reco_") and isinstance(payload.get(key), list)
        ]

        return {
            "source": "reco_v3",
            "source_name": "RECO Elprisprognos v3",
            "area": zone,
            "region": zone,
            "region_source": "zone",
            "region_declared_by_source": True,
            "currency": "SEK",
            "unit": "kWh",
            "price_basis": unit_text or "Price basis not declared by RECO live endpoint.",
            "unit_declared_by_source": bool(unit_text and "kwh" in unit_text.lower()),
            "currency_declared_by_source": bool(unit_text and "sek" in unit_text.lower()),
            "timezone": SOURCE_TIME_ZONE,
            "resolution": f"PT{forecast_resolution}M",
            "resolution_minutes": forecast_resolution,
            "prices_resolution_minutes": price_resolution,
            "generated_at": (
                generated_at.isoformat()
                if generated_at
                else payload.get("generated_utc")
            ),
            "schema_version": payload.get("schema"),
            "accuracy": None,
            "days": days,
            "model": "v3",
            "model_version": run_version,
            "run_kind": "V3" if issued_at_ms is not None else None,
            "run_source": "reco_v3[]",
            "run_issued_at": issued_at_dt.isoformat() if issued_at_dt else None,
            "run_issued_at_ms": issued_at_ms,
            "run_point_count": len(run_points),
            "has_current_run": bool(run_points),
            "available_models": available_models,
            "archive_run_count": run_count,
            "forecast_start": (
                _local_datetime(selected_points[0]).isoformat()
                if selected_points
                else None
            ),
            "forecast_end": (
                _local_datetime(
                    selected_points[-1] + forecast_resolution * 60_000
                ).isoformat()
                if selected_points
                else None
            ),
            "feed_source": feed_source,
            "price_description": price_description,
            "feed_schema": payload.get("schema"),
            "range_utc": payload.get("range_utc"),
            "approved_for_control": approved,
            "source_data_notes": (
                f"Live RECO feed declares zone {zone} and unit "
                f"{unit_text or 'not supplied'}. prices[] is the Nord Pool "
                "day-ahead/reference series; future V3 predictions are taken "
                "from the newest still-valid issued_at group in reco_v3[]. "
                "The reco_v1, reco_v2 and reco_v3_research arrays are not used. "
                + (
                    "The feed explicitly sets approvedForControl=false; do not "
                    "use V3 predictions for automatic control."
                    if approved is False
                    else "The feed does not grant explicit approval for control."
                    if approved is not True
                    else "The feed sets approvedForControl=true."
                )
            ),
        }

    @staticmethod
    def _parse_legacy(
        payload: dict[str, Any], area_label: str, now_local: datetime
    ) -> dict[str, Any]:
        """Keep compatibility with the earlier v3-archive.json shape."""
        raw_prices = _parse_pair_list(payload.get("prices"), "prices")
        raw_runs = payload.get("runs")
        if not isinstance(raw_runs, list):
            raise UnagiApiDataError("Legacy RECO archive is missing runs[]")

        now_ms = int(now_local.timestamp() * 1000)
        today = now_local.date()
        available_models = sorted(
            {
                str(run.get("model"))
                for run in raw_runs
                if isinstance(run, dict) and run.get("model") is not None
            }
        )

        candidates: list[tuple[int, dict[str, Any], list[tuple[int, float]]]] = []
        for run in raw_runs:
            if not isinstance(run, dict) or run.get("model") != "v3":
                continue
            try:
                issued_at = _epoch_ms(run.get("issued_at"), "runs[].issued_at")
                points = _parse_pair_list(run.get("points"), "runs[].points")
            except UnagiApiDataError:
                continue

            run_resolution = _validated_resolution(
                run.get("resolution_minutes"),
                _infer_resolution([timestamp for timestamp, _ in points]),
            )
            if issued_at > now_ms + 5 * 60_000:
                continue
            if not any(
                timestamp + run_resolution * 60_000 > now_ms
                for timestamp, _ in points
            ):
                continue
            candidates.append((issued_at, run, points))

        price_resolution = _infer_resolution(
            [timestamp for timestamp, _ in raw_prices]
        )
        if candidates:
            issued_at_ms, selected_run, run_points = max(
                candidates, key=lambda candidate: candidate[0]
            )
            forecast_resolution = _validated_resolution(
                selected_run.get("resolution_minutes"),
                _infer_resolution(
                    [timestamp for timestamp, _ in run_points], price_resolution
                ),
            )
            issued_at_dt = _local_datetime(issued_at_ms)
            run_version = selected_run.get("version")
            if run_version is not None:
                run_version = str(run_version)
            run_kind = selected_run.get("kind")
            run_source = selected_run.get("source")
        else:
            issued_at_ms = None
            selected_run = {}
            run_points = []
            forecast_resolution = price_resolution
            issued_at_dt = None
            run_version = None
            run_kind = None
            run_source = None

        days = _combine_price_and_forecast_days(
            raw_prices,
            price_resolution,
            run_points,
            forecast_resolution,
            issued_at_dt,
            today,
            run_version,
        )
        selected_points = [timestamp for timestamp, _ in run_points]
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
                "Not declared in the legacy RECO archive. Values are passed "
                "through unchanged; SEK/kWh is the integration display assumption."
            ),
            "unit_declared_by_source": False,
            "currency_declared_by_source": False,
            "timezone": SOURCE_TIME_ZONE,
            "resolution": f"PT{forecast_resolution}M",
            "resolution_minutes": forecast_resolution,
            "prices_resolution_minutes": price_resolution,
            "generated_at": issued_at_dt.isoformat() if issued_at_dt else None,
            "schema_version": None,
            "accuracy": None,
            "days": days,
            "model": "v3",
            "model_version": run_version,
            "run_kind": run_kind,
            "run_source": run_source,
            "run_issued_at": issued_at_dt.isoformat() if issued_at_dt else None,
            "run_issued_at_ms": issued_at_ms,
            "run_point_count": len(run_points),
            "has_current_run": bool(run_points),
            "available_models": available_models,
            "archive_run_count": len(raw_runs),
            "forecast_start": (
                _local_datetime(selected_points[0]).isoformat()
                if selected_points
                else None
            ),
            "forecast_end": (
                _local_datetime(
                    selected_points[-1] + forecast_resolution * 60_000
                ).isoformat()
                if selected_points
                else None
            ),
            "feed_source": None,
            "price_description": None,
            "feed_schema": "legacy-v3-archive",
            "range_utc": None,
            "approved_for_control": None,
            "source_data_notes": (
                "Legacy RECO archive does not declare bidding area, currency, "
                "unit, tax basis or confidence bounds. The configured area is "
                "only an entity label. model='market' runs are not used; the "
                "newest eligible model='v3' run is used."
                if run_points
                else "Legacy RECO archive has no current/future model='v3' run; "
                "only prices[] is exposed until a new V3 run appears."
            ),
        }
