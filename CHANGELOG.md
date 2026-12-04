# Changelog

## 0.2.0

- Add a setup-time provider selector for Unagi and RECO Elprisprognos v3.
- Normalize both providers to the same Nordpool-style sensor attributes while preserving each provider's native interval.
- Add RECO archive parsing that selects the newest eligible `model: "v3"` run and deliberately ignores `model: "market"`.
- Keep existing Unagi config entries, unique IDs, device identifiers, and entity IDs compatible with 0.1.0.
- Add RECO source/model metadata, archive limitations, and source-specific dashboard instructions.
- Advance the current sensor value locally at the native interval between network polls.
- Order timezone-aware periods by absolute timestamp to handle the repeated hour at the end of daylight-saving time.
- Update GitHub Actions checkout/setup actions to Node 24-compatible major versions.
