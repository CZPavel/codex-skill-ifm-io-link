---
name: ifm-io-link
description: Safe, evidence-driven integration for IFM and generic IO-Link masters, sensors, actuators, IODD files, IFM IoT Core REST/JSON, moneo REST/MQTT, ISDU, PDIn/PDOut, events, diagnostics, and industrial protocol selection. Use for Czech or English requests involving IFM, IO-Link, IODD XML/ZIP, AL13xx/AL19xx masters, O1D110, OPD101, DV2131, moneo, MQTT, OPC UA, PROFINET, EtherNet/IP, EtherCAT, Modbus TCP, process-data decoding, parameter reads, or guarded device writes. Do not use for unrelated networking or unapproved production/device mutations.
---

# IFM and IO-Link workflow

1. Identify the exact product, vendor ID, device ID, firmware, master model, port, and IODD revision. Never reuse a map from a similar article number.
2. Classify evidence as `official`, `empirical`, `derived`, or `unverified`. Prefer the exact local IODD/manual, then current vendor and IO-Link Community sources.
3. Discover the live IFM IoT Core tree before assuming addresses. Read identity and process-data length before decoding.
4. Parse the IODD with `scripts/inspect_iodd.py` or load the matching bundled profile. Decode with `scripts/decode_process_data.py`.
5. Keep transport success separate from physical interpretation. Validate HTTP status, IoT Core `code`, value presence, hex syntax, length, offsets, signedness, scaling, units, special values, and device state.
6. Default to offline analysis or read-only access. Treat PDOut, ISDU writes, System Commands, Data Storage, teach, reset, firmware, network, and fieldbus changes as mutations.
7. Before any mutation require explicit user approval, exact identity, a pre-read backup, ownership check against the PLC/fieldbus, an isolated target, and a rollback. Use the bundled client's `--apply` and identity confirmation gates.

## Load only the relevant reference

- Safety, evidence, and troubleshooting: `references/workflow-safety.md`
- IODD parsing and process-data rules: `references/iodd-process-data.md`
- IFM IoT Core REST calls: `references/ifm-iot-core-rest.md`
- moneo REST and MQTT: `references/moneo-mqtt.md`
- Protocol selection: `references/protocol-selection.md`
- AL1304 and AL1306 masters: `references/device-al1304-al1306.md`
- O1D110: `references/device-o1d110.md`
- OPD101 and the separate OPD100 frame example: `references/device-opd101.md`
- DV2131: `references/device-dv2131.md`
- Machine-readable verified profiles: `references/device-profiles.json`
- Source provenance: `references/source-registry.json`

## Tools

```powershell
python scripts/inspect_iodd.py path\to\IODD.xml
python scripts/inspect_iodd.py path\to\IODD.zip --output profile.json
python scripts/verify_sources.py --project-root C:\path\to\local-source-corpus
python scripts/decode_process_data.py references/device-profiles.json O1D110 0320000000390001
python scripts/ifm_iot_core_client.py --base-url http://192.0.2.10 tree
python scripts/ifm_iot_core_client.py --base-url http://192.0.2.10 --port 1 pdin
python scripts/moneo_api_client.py --base-url https://example.moneo.ifm nodes
python scripts/opd_profile_frames.py decode --x-frames x.json --z-frames z.json
```

Use TEST-NET addresses in generated examples. Supply moneo tokens through `MONEO_PAT`; never place credentials in arguments, output, source files, or logs.

## Delivery checklist

- Exact identities, revisions, evidence level, and source IDs are stated.
- Raw and decoded values are both preserved.
- Reserved bits and special values are not presented as measurements.
- Endianness and IODD LSB-based `bitOffset` are handled explicitly.
- Timeouts, malformed replies, offline ports, and wrong identities fail closed.
- No write is executed without the complete mutation gate and an approved rollback.
- Raw vendor manuals, archives, logos, credentials, and private project data are not copied into deliverables.
