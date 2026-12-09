---
name: ifm-io-link
description: Safe, evidence-driven integration for IFM IO-Link masters, sensors, actuators, IODD files, IoT Core REST/JSON, AL1590 embedded Node-RED, moneo REST/MQTT, diagnostics and O2D542/O2D5xx vision. Use for Czech or English requests involving AL1304, AL1306, AL1590, AL1900, AL1901, O1D110, OPD101, DV2131, DP1617, TLS and first login, ISDU, PDIn/PDOut, OPC UA, PROFINET, EtherNet/IP, EtherCAT, Modbus TCP, guarded device writes, O2D542 headless IP/firmware/reset, XML-RPC, PCIC, or the shared Python CLI/MCP/simulator. Do not use for unrelated networking or unapproved device mutations.
---

# IFM and IO-Link workflow

Set the installed root once; never depend on the current working directory:

```powershell
$SkillRoot = (Resolve-Path (Join-Path $env:USERPROFILE ".codex\skills\ifm-io-link")).Path
```

1. Identify exact product, vendor/device ID, firmware, master, port and IODD revision. Never reuse a map from a similar article number.
2. Classify every material claim as `official`, `empirical`, `derived` or `unverified`.
3. Resolve the exact IODD/variant. Read any conditional-map ISDU selector before decoding.
4. Discover the live IoT Core tree; separate logical service, typical path and actual discovered path.
5. Read raw data, validate length and byte order, then decode. Preserve raw and interpreted output.
6. Diagnose transport, device and interpretation failures separately.
7. Default to offline/read-only. Use the guarded client for any approved mutation.

## Route by device and operation

- O2D542 and O2D5xx: use `references/o2d542-connector.md` for diagnosis, backup, AF/AE and PCIC. For direct IP, fieldbus, firmware and factory service on the verified O2D542 AA, read `references/o2d542-headless-service.md`. Pin the hardware identity and keep one operator.

- AL1590: use `references/al1590-automation.md` for CLI and Node-RED Admin on FW 1.7.0.2 and 1.8.0.1. Use `references/al1590-firmware.md` for the verified online update and `references/master-al1590-monitoring.md` for health data and control coverage. Read `references/master-al1590-profinet.md` for onboarding and PLC evidence.
- Master, sensor and IODD requests: follow the IO-Link sequence above. Select a named target with read-only permissions by default. The shared CLI, MCP server and loopback simulator are documented in `references/shared-connector.md`.
- Local document evidence: use the user-configured verified index and selection manifest. Device behavior must be tied to the exact model and firmware.

## Load only the relevant rule

- IODD/model/scaling: `references/iodd-process-data.md`
- Byte and bit order: `references/byte-order.md`
- OPD101, BLOB boundary and OPD100 distinction: `references/device-opd101.md`
- KTE309 and KTE111 IODD variant selection: `references/device-kte309.md`
- O2x, O3x and ifm3d source routing: `references/vision-and-3d.md`
- IFM REST discovery/auth/TLS: `references/ifm-iot-core-rest.md`
- Write gates/readback/rollback: `references/write-safety.md`
- General evidence/troubleshooting: `references/workflow-safety.md`
- moneo REST/MQTT: `references/moneo-mqtt.md`
- Protocol selection: `references/protocol-selection.md`
- Device/master specifics: `references/device-*.md`
- Schema/profile collection: `references/device-profile.schema.json`, `references/device-profiles.json`
- AL1304/AL1306 DataLine and AL1900/AL1901 CabinetLine: `references/device-al1304-al1306.md`, `references/device-al1900-al1901.md`
- AL1590 master capability, directional PROFINET mapping and evidence limits: `references/master-capabilities.md`, `references/master-al1590-profinet.md`
- DP1617 four IODD identities, payload lengths and power constraints: `references/device-dp1617.md`
- Local full evidence/machine retrieval: `references/knowledge-lookup.md`, `scripts/ifm_kb_lookup.py`
- Provenance: `references/source-registry.json`

## Deterministic tools

```powershell
python (Join-Path $SkillRoot "scripts\ifmctl.py") --help
python (Join-Path $SkillRoot "scripts\inspect_iodd.py") IODD.zip --product-id OPD101 --output profile.json
python (Join-Path $SkillRoot "scripts\decode_process_data.py") (Join-Path $SkillRoot "references\device-profiles.json") DV2131 0101 --mode-value V_OperatingMode=0
python (Join-Path $SkillRoot "scripts\opd_profile_frames.py") classify --device-id 1261 005A0000005F000001F4FB00FF06FB00007DFB02
python (Join-Path $SkillRoot "scripts\ifm_iot_core_client.py") --base-url https://master.example --ca-file plant-ca.pem --port 1 discover
python (Join-Path $SkillRoot "scripts\moneo_api_client.py") --base-url https://moneo.example nodes
```

Use per-target `auth_env` for IoT Core credentials, or the defaults `IFM_IOT_USERNAME`, `IFM_IOT_PASSWORD` and `IFM_IOT_TOKEN`. Node-RED Admin has a separate token reference. moneo uses `MONEO_PAT`. Keep TLS verification enabled and credentials out of URLs and logs.

## Required delivery checks

- State exact identity, revisions, evidence and source IDs.
- Reject ambiguous variants/maps, wrong length/identity and unresolved measurement scale.
- Evaluate special values before scaling.
- Treat master capability profiles separately from sensor IODDs. AL1590 is not an AL13xx port-path template.
- `identity` is sensor identity; `master-identity` reads master fields; `api-identity` reads `/getidentity` without assuming tree access. Bind mutations to `--expected-master-serial` and the exact discovered `--port-path` when required.
- Never apply the OPD100 32-byte algorithm to OPD101 device ID 1261.
- Never write without the complete gate, exclusive backup, ownership confirmation and rollback.
- Never publish vendor binaries, credentials, private addresses or Codex state.
