# Renault Twingo III Electric — development plan

## Status on 22 December 2026

This branch contains 0.3.1a7. See [the version-specific guide](TWINGO_TEST.md) for recorded results and [adapter notes](TWINGO_ADATTATORI.md) for open hardware questions. A documentation review compiled 37 Python files offline. The full integration suite and physical vehicle tests were not run during that review. The milestones below are a plan, not a record of acceptance.

For a newer local build, obtain its actual sources and tests, compare its action schemas, review safety checks and remove private data before proposing any public changes. Preserve existing vehicle profiles and use a separate development branch.

Experimental local Home Assistant integration; no HACS publication or upstream PR until explicitly approved.

## Milestones
1. Inspect upstream transport, ECU addressing, profile registry and tests.
2. Identify Twingo-specific read-only data identifiers, response headers, scaling and provenance. Review GPL database licensing before reuse; do not copy GPL code into MIT files indiscriminately.
3. Implement explicit Renault response addressing and protocol support as required, preserving existing vehicle profiles.
4. Add Twingo profile with unverified fields clearly marked. Prioritize SOC, SOH, range, odometer, pack voltage/current and temperatures.
5. Add bounded diagnostic sweep, raw transcripts and simulated tests for success, timeout, malformed frames, disconnect and sleep. No ECU writes, security access, routine control, fault clearing or keepalive sessions.
6. Run upstream and new tests offline. Install locally only after validation; retain rollback path. No ESPHome firmware changes by default.
7. One stationary vehicle session: GATT discovery, adapter identification, read-only ECU queries, compare dashboard values, observe charging if practical, disconnect and verify sleep. Monitor existing BMS continuity.
8. Review data freshness, conservative polling, backoff and automatic reconnection. Keep last valid values with timestamps. Avoid polling sleeping vehicle. Validate before enabling automatic polling.

## Acceptance criteria
- No regression in existing profiles or existing battery monitoring.
- No unsupported values represented as verified measurements.
- Bounded requests and reliable disconnect on failure.
- No personal identifiers, VIN, MAC addresses or local network details committed to public repository.
- No release or HACS distribution during development.
