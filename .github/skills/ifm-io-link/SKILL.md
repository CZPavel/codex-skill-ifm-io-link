---
name: ifm-io-link
description: Safe, evidence-driven integration for IFM and generic IO-Link masters, sensors, actuators, IODD files, IFM IoT Core REST/JSON, moneo REST/MQTT, ISDU, PDIn/PDOut, events, diagnostics, and industrial protocol selection. Use for Czech or English requests involving IFM, IO-Link, IODD XML/ZIP, AL13xx/AL19xx masters, O1D110, OPD101, DV2131, moneo, MQTT, OPC UA, PROFINET, EtherNet/IP, EtherCAT, Modbus TCP, process-data decoding, parameter reads, or guarded device writes. Do not use for unrelated networking or unapproved production/device mutations.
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

## Load only the relevant rule

- IODD/model/scaling: `references/iodd-process-data.md`
- Byte and bit order: `references/byte-order.md`
- OPD101, BLOB boundary and OPD100 distinction: `references/device-opd101.md`
- IFM REST discovery/auth/TLS: `references/ifm-iot-core-rest.md`
- Write gates/readback/rollback: `references/write-safety.md`
- General evidence/troubleshooting: `references/workflow-safety.md`
- moneo REST/MQTT: `references/moneo-mqtt.md`
- Protocol selection: `references/protocol-selection.md`
- Device/master specifics: `references/device-*.md`
- Schema/profile collection: `references/device-profile.schema.json`, `references/device-profiles.json`
- Provenance: `references/source-registry.json`

## Deterministic tools

```powershell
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
- Treat AL1304/AL1306 as master integration references, not sensor profiles.
- Never apply the OPD100 32-byte algorithm to OPD101 device ID 1261.
- Never write without the complete gate, exclusive backup, ownership confirmation and rollback.
- Never publish vendor binaries, credentials, private addresses or Codex state.
