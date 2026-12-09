---
name: ifm-io-link
description: Safe, evidence-driven integration for IFM and generic IO-Link masters, sensors, actuators, IODD files, IFM IoT Core REST/JSON, moneo REST/MQTT, ISDU, PDIn/PDOut, events, diagnostics, industrial protocol selection, and IFM O2D542/O2D5xx vision. Use for Czech or English requests involving IFM, IO-Link, IODD XML/ZIP, AL13xx/AL15xx/AL19xx masters, AL1304, AL1306, AL1590, AL1900, AL1901, O1D110, OPD101, DV2131, DP1617, moneo, MQTT, OPC UA, PROFINET, EtherNet/IP, EtherCAT, Modbus TCP, process-data decoding, parameter reads, guarded device writes, ifm Vision Assistant, XML-RPC backup, PCIC triggers and results, or the shared IFM CLI/MCP/simulator. Do not use for unrelated networking or unapproved production/device mutations.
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

- O2D542 and O2D5xx: use `references/o2d542-connector.md` for target diagnosis, static IP, native backup, camera-side AF/AE, PCIC trigger/result/image, and the vendor GUI update and reset. Identify the camera by model and MAC or serial. Keep one operator and release GUI edit before scripting.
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

Credentials come only from `IFM_IOT_USERNAME`, `IFM_IOT_PASSWORD`, `IFM_IOT_TOKEN` or `MONEO_PAT`. Never disable TLS verification, log credentials, or embed them in URLs.

## Required delivery checks

- State exact identity, revisions, evidence and source IDs.
- Reject ambiguous variants/maps, wrong length/identity and unresolved measurement scale.
- Evaluate special values before scaling.
- Treat master capability profiles separately from sensor IODDs. AL1590 is not an AL13xx port-path template.
- `identity` is sensor identity; `master-identity` reads master fields; `api-identity` reads `/getidentity` without assuming tree access. Bind mutations to `--expected-master-serial` and the exact discovered `--port-path` when required.
- Never apply the OPD100 32-byte algorithm to OPD101 device ID 1261.
- Never write without the complete gate, exclusive backup, ownership confirmation and rollback.
- Never publish vendor binaries, credentials, private addresses or Codex state.
