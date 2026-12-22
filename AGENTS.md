# OBD BLE contributor instructions

Start with [the branch guide](GEMINI.md), [README](README.md) and [manifest](custom_components/obd_ble/manifest.json). Establish the checked-out revision and the installed version separately. If they differ, describe the gap and preserve the installed component before proposing a replacement.

## Source map

- `custom_components/obd_ble/vehicles/registry.py` selects vehicle profiles. Keep identification, response addressing, units, scaling and validity rules specific to each profile.
- `elm/transport.py`, `elm/elm327.py` and `elm/obd.py` under the component handle the BLE transport, ELM commands and frame parsing. Check timeout, cleanup, disconnect and retry limits together.
- Review `config_flow.py`, `coordinator.py`, entity definitions and diagnostics before changing setup or data freshness. Keep identifiers stable. Missing data must not become a fabricated zero.
- For Twingo use the [dedicated branch](https://github.com/otakon87/ha-obd-ble/tree/feature/renault-twingo-electric). Review its `services.yaml`, `twingo.py`, adapter definitions, vehicle profile, sweep plan and test documentation together. A local build may expose additional actions. Do not infer their behavior from an older schema.

## Validation and release

Use isolated environments with the dependencies specified in the [test workflow](.github/workflows/test.yml). Run `ruff check .`, `pytest tests/unit -q` and `pytest tests/components -q` in the matching environments. Report skipped checks and reasons. A successful import or compile check alone gives no evidence of vehicle compatibility.

Keep Twingo diagnostics bounded, manual and read-only. Preserve disconnect paths and safeguards for other BLE devices. Do not add ECU writes, fault clearing, automated wake-ups or keepalive loops. Do not connect to a real vehicle, modify firmware, deploy, publish a release or submit upstream changes without explicit approval for that action.

Use synthetic fixtures and review provenance and licensing before adding definitions. Exclude real identifiers and private traces. For a deployment plan record the exact starting version, preserve a complete copy outside the component directory, verify the new schema offline and specify how to restore the previous files without destroying configuration entries.
