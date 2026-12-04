# Swedish Electricity Price Forecast for Home Assistant

A HACS-compatible Home Assistant custom integration that imports Swedish electricity-price data from either **Unagi** or **RECO Elprisprognos v3**.

Both providers are normalized to a common sensor interface with Nordpool-style `today`, `tomorrow`, `raw_today` and `raw_tomorrow` attributes. The source's native time resolution is preserved.

## Features

- Select the prediction source during setup:
  - **Unagi** — area-specific public forecast JSON.
  - **RECO Elprisprognos v3** — archived V3 prediction runs.
- Choose an area label (`SE1`–`SE4`). For RECO this is only a label because the archive does not publish an area. The single RECO archive can be configured once; it is not a separate feed for each bidding area.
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

- Endpoint: `https://reco-elprislabb.sethakan.chatgpt.site/v3-archive.json`
- Native resolution in the supplied archive: **15 minutes**.
- `prices` is a continuous series of `[Unix milliseconds, value]` pairs. In the inspected archive it contained 960 quarter-hour records spanning ten days, including the current day.
- `runs` contains archived model snapshots. Each run has `model`, `issued_at`, `version`, `resolution_minutes`, `kind`, `source` and `points`.
- Each `points` item is `[Unix milliseconds, value]`.
- The integration selects the latest valid run with `model == "v3"` and remaining future points. The separate `model == "market"` records are deliberately not substituted for the requested V3 model.
- In the supplied archive, the latest V3 run was version `v0.1.6-adaptive-sheet-date-fix`, issued on 2026-12-04 at 11:04 Europe/Stockholm, with 192 points covering 2026-12-05 and 2026-12-06.
- The `prices` array is used for the current day's reference-price periods. The selected V3 run supplies future prediction periods.
- The archive does not provide low/high confidence bounds, so `low` and `high` remain `None`.
- The archive does **not** declare bidding area, currency, unit or tax/fee basis. The area selected during setup is only an entity label; it does not filter the source data. Values are passed through unchanged. `SEK/kWh` is the integration's display assumption, not metadata verified from the archive.

**Important:** Before using RECO values in cost calculations or automatic energy-control decisions, verify with the feed owner which Swedish bidding area the series represents and the exact currency/tax/fee basis.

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

The RECO `SE3` suffix is a user-selected label only; the archive itself does not identify a bidding area.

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

`tomorrow_valid` is true only when the source provides a full day marked as actual. A speculative RECO V3 run therefore leaves it false.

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
