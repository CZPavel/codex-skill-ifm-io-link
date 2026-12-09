# Changelog

## 1.5.0

- Document verified online AL1590 upgrade from 1.7.0.2 to 1.8.0.1 and separate Recovery fallback.
- Confirm Node-RED 5.0.9 on AL1590 1.8.0.1 through HTTPS, synthetic flow execution, original revision restoration and stop. Record runtime state and diagnostic API evidence.
- Add a read-only AL1590 health snapshot to shared diagnostics with device timestamps, host receive times and per-signal IoT result codes.

## 1.4.1

- Accept the flat node-set inventory returned by Node-RED 4.1.4 when validating available flow types.
- Document direct-XI1 hardware verification on AL1590 1.7.0.2, including HTTPS port 1880, Bearer login, CLI inventory, deployment, synthetic result, rollback to the original revision, token revocation and stop.

## 1.4.0

- Add guarded headless O2D542 AA IP configuration, PROFINET disable, temporary recovery address, firmware service and factory reset through a Python API and CLI.
- Add AL1590 1.7.0.2 device evidence, per-target IoT Core credentials, verified HTTPS routing, diagnostics and scoped Application Tag export, write and restore through Python, CLI and MCP.
- Add Node-RED Admin API v2 inventory, scoped export, fixed synthetic flow generation, revision-aware deploy, verification and rollback. The Admin workflow has offline and local-runtime evidence. The AL1590 lab unit reported Node-RED stopped.

## 1.3.0

- Add `doctor` to check the O2D target, identity pin, discovered address and application state.
- Add guarded camera-side autofocus and automatic exposure with readback on the validated O2D542 firmware.
- Require strict image correlation in Node-RED and MCP. Send correlated frames as native MCP image content and retain valid OK/NOK results with a warning when a frame is unavailable.
- Preserve the identity, backup, phase and session cleanup in uncertain camera mutation errors across CLI and MCP.
- Add Windows CI coverage for the distributed flow and connector interfaces.

## 1.2.0

- Shared Python connector, `ifmctl`, MCP stdio server and standalone network simulator.
- O2D542 XML-RPC and PCIC integration. O2D542 AA firmware 1.25.9509 confirmed live for discovery, configuration export, application editing, program import and recovery, software trigger, fresh result and correlated JPEG.
- Stateful AL1304/O1D110 and O2D542 simulated profiles and a Node-RED inspection flow.
- Named targets, identity-bound write permissions, MCP file scopes and continued compatibility with the earlier IoT Core, IODD, moneo and KB scripts.
- Broader device references for AL1900, AL1901 and DP1617, verified KB lookup and an evidence-scoped AL1590/PROFINET analysis.
- Firmware update, full camera configuration recovery, PLC integration and other vision models have their own acceptance boundaries.
