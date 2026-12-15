# Changelog

## 0.2.1

- Change the RECO endpoint to `https://sector7.nu/reco-v3.php`.
- Add support for `reco-elprislabb-live-v1` responses with flat `reco_v3[]` rows instead of `runs[]`.
- Group V3 points by their per-row `issued_at` value and select the newest still-valid snapshot, avoiding mixed model runs at duplicate timestamps.
- Validate the live feed's declared zone against the configured bidding area; the current endpoint declares SE3.
- Read explicit SEK/kWh ex-VAT-and-fees unit metadata and expose the source's `approvedForControl` flag.
- Keep backward compatibility with the previous `v3-archive.json` (`runs[]`) schema.

## 0.2.0

- Add a setup-time provider selector for Unagi and RECO Elprisprognos v3.
- Normalize both providers to the same Nordpool-style sensor attributes while preserving each provider's native interval.
- Add RECO archive parsing that selects the newest eligible `model: "v3"` run and deliberately ignores `model: "market"`.
- Keep existing Unagi config entries, unique IDs, device identifiers, and entity IDs compatible with 0.1.0.
- Add RECO source/model metadata, archive limitations, and source-specific dashboard instructions.
- Advance the current sensor value locally at the native interval between network polls.
- Order timezone-aware periods by absolute timestamp to handle the repeated hour at the end of daylight-saving time.
- Update GitHub Actions checkout/setup actions to Node 24-compatible major versions.
