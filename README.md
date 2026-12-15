# Swedish Electricity Price Forecast for Home Assistant

A HACS-compatible Home Assistant custom integration that imports Swedish electricity-price data from either **Unagi** or **RECO Elprisprognos v3**.

Both providers are normalized to a common sensor interface with Nordpool-style `today`, `tomorrow`, `raw_today` and `raw_tomorrow` attributes. The source's native time resolution is preserved.

## Features

- Select the prediction source during setup:
  - **Unagi** — area-specific public forecast JSON.
  - **RECO Elprisprognos v3** — live V3 forecast feed with archived model snapshots.
- Choose an area. Unagi supports `SE1`–`SE4`; the current RECO live endpoint currently provides `SE3` only and declares that zone in its response. The RECO feed can be configured once.
- Select a network polling interval: **3, 6, 12 or 24 hours** (default **6 hours**).
- One coordinated HTTP request per configured entry and interval.
- No per-entity polling and no tight retry loop.
- The current price advances locally at the source's native interval without another HTTP request.
- Nordpool-compatible attributes:
  - `today`, `tomorrow`
  - `raw_today`, `raw_tomorrow`
  - `current_price`, `tomorrow_valid`
  - `average`, `min`, `max`, `mean`
  - `off_peak_1`, `peak`, `off_peak_2`
  - `low_price`, `price_percent_to_average`
  - `region`, `currency`, `unit`
- Extended attributes `day_2` … `day_7` and `raw_day_2` … `raw_day_7`.
- `raw_forecast` keeps the rich source period data and forecast metadata.
- Diagnostics report source/model/interval information without duplicating complete forecast arrays.
- Large list attributes are excluded from Recorder storage.

## Installation through HACS

1. In HACS, open **Custom repositories**.
2. Add `https://github.com/sixuniform/home-assistant-unagi` and choose **Integration**.
3. Install **Swedish Electricity Price Forecast (Unagi / RECO)**.
4. Restart Home Assistant.
5. Go to **Settings → Devices & services → Add integration**.
6. Select **Swedish Electricity Price Forecast**.
7. Choose the source, then its area label and polling interval.

The data source is selected when creating an entry. To use the other provider, add a second integration entry. Existing 0.1.0 Unagi entries remain Unagi automatically after updating.

## Data sources

### Unagi

- Endpoint: `https://catch.unagieel.net/v1/forecast/{SE1..SE4}.json`
- The source explicitly identifies its bidding area.
- Native resolution: **60 minutes**.
- Provides forecasts up to about seven days ahead, plus actual/settled days and 80% low/high intervals.
- `today` / `raw_today` and `tomorrow` / `raw_tomorrow` contain 24 hourly periods on a normal day.
- Its source price basis is SEK/kWh excluding VAT, grid fees and retailer markup; values are passed through unchanged.

Unagi's forecast and accuracy data are stated by its provider to be free for personal, non-commercial use with attribution. Commercial use requires permission from Unagi.

### RECO Elprisprognos v3

- Endpoint: `https://sector7.nu/reco-v3.php`
- Live schema: `reco-elprislabb-live-v1`.
- The current endpoint declares `zone: SE3`, `resolution_minutes: 15`, and `unit: SEK/kWh exkl moms och avgifter`. The configured area must match the endpoint's `zone`; the current endpoint is an SE3 feed, not four separate area feeds.
- `prices` contains `[Unix milliseconds, value]` pairs from the source's `nordpool_day_ahead_official_with_reference_history` series. Past dates are ignored by the sensor; current/future official price periods are preferred over model forecasts when complete.
- `reco_v3` contains flat rows of `[period_start_epoch_ms, value, run_issued_epoch_ms, "V3", version]`. The integration groups rows by `run_issued_epoch_ms` and selects the newest eligible snapshot with remaining future periods. This prevents values from different forecast runs being mixed together.
- `reco_v1`, `reco_v2` and `reco_v3_research` are retained by the source but are not used for the RECO V3 price sensor. The separate research W/WJ series are not assumed to be confidence bounds.
- `latest_runs` is source status metadata; the V3 selection is taken from the issued-at groups in `reco_v3`.
- The endpoint explicitly reports `approvedForControl: false` in the supplied live response. The integration exposes this as `source_approved_for_control`; **do not use RECO model forecasts for automated EMS control while this flag is false**.
- Values are passed through unchanged. The source declares SEK/kWh excluding VAT and fees. No additional tax, grid fee or retailer markup is applied.
- The parser remains backward-compatible with the previous `v3-archive.json` format (`prices` + `runs[]`) for users or installations still receiving that shape.

**Important:** Although the live feed identifies SE3 and gives its price unit/basis, its `approvedForControl` field is currently false. Treat the V3 series as an informational forecast until the provider explicitly changes that status and its control-use terms are clear.

## Polling and local updates

The polling interval applies to network requests only. The sensor advances from its cached data at the provider's native interval:

- Unagi: once per hour.
- RECO: every 15 minutes.

Changing the polling interval does not change the provider's actual forecast publication schedule. Six hours is the default compromise; use 3 hours only when you want to check more frequently for a new run.

Open **Settings → Devices & services → the integration entry → Configure** to change the polling interval.

## Entities and attributes

For an Unagi SE3 entry:

```text
sensor.unagi_se3
```

For a RECO entry labelled SE3:

```text
sensor.reco_v3_se3
```

The RECO `SE3` suffix matches the live feed's declared `zone: SE3`. If the feed changes zone, the configured area must be changed to match.

Both entities expose the common arrays:

```yaml
today:
  - 1.2345
  - 1.2100
  # Native source periods for today

tomorrow:
  - 1.4567
  - 1.4200
  # Forecast or actual periods for tomorrow

raw_today:
  - start: 2026-12-04 00:00:00+01:00
    end: 2026-12-04 00:15:00+01:00
    value: 1.2345
```

`tomorrow_valid` is true only when the source provides a full day marked as actual/official. A day containing only speculative RECO V3 values leaves it false.

The `raw_forecast` attribute preserves the common `start`, `end`, `value`, `forecast`, `low`, `high`, `kind` and horizon information, plus model metadata when available.

## Example dashboard

An example Plotly dashboard is included at:

`examples/unagi_speculative_dashboard.yaml`

Requires:
- Plotly Graph Card (`custom:plotly-graph`)
- This integration

The example defaults to `sensor.unagi_se3`. To use RECO labelled SE3, replace all occurrences of `sensor.unagi_se3` with `sensor.reco_v3_se3`. The chart automatically uses the native 60-minute or 15-minute interval. RECO does not provide the uncertainty interval shown by Unagi, so the example only displays that band when bounds are actually present.

## License and attribution

The Home Assistant integration code in this repository is MIT licensed.

Unagi data is provided by Unagi and remains subject to Unagi's separate personal/non-commercial use and attribution terms. This repository does not redistribute Unagi's source code.

RECO data is fetched from the public archive URL at runtime. The archive itself does not include license or data-use terms; users should check the provider's terms before redistribution or commercial use.
