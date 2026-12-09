# Validation

The automated suite is offline. It uses MIT synthetic IODDs, golden vectors, a loopback IFM IoT Core mock and mocked moneo HTTPS responses.

Covered:

- main/localized XML, multi-IODD ZIP ambiguity, multiple variants, sibling conditions, datatype/record references, localization, units and source evidence;
- Integer/UInteger/Boolean/Float/String/OctetString, unknown types, non-byte-aligned signed data, enums, special values and unresolved scaling;
- O1D110, OPD101 MDC scale bytes and DV2131 selector values 0/1;
- 20-byte OPD101 PDIn versus derived-only 32-byte OPD100-style classification and explicit device-ID 1261 refusal;
- IFM request codes, discovery, profile/access/length validation, identity/ownership confirmations, dry-run, exclusive backup, write-only System Command handling, readback success/mismatch, TLS/auth configuration and redaction;
- moneo Bearer authentication, query generation and 429 retry;
- JSON Schema validation, Python compileall, official `quick_validate.py`, cross-working-directory CLI smoke tests and absence of vendor binaries/private data.
- O2D target diagnosis and empty application inventory, camera-side AF/AE sequencing, result validation, readback and timeout cleanup on the simulator.
- Distributed Node-RED flow tested on Windows, including instrumented CLI launches and PCIC trigger counts on loopback.
- Official MCP Python SDK calls covering correlated JPEG/PNG image content and error parity with CLI after uncertain import and save.

CI runs Python 3.11, 3.12, 3.13 and 3.14 on Linux and a focused integration suite on Windows with Node.js 24.

Not automated:

- live master/sensor connectivity and PLC ownership behavior;
- firmware-specific endpoint/authentication differences;
- OPD101 high-resolution BLOB dataset content.

Those require exact hardware/firmware, an isolated maintenance window and separate approval. Unsupported OPD101 BLOB content does not block safe 160-bit PDIn decoding.

## O2D542 AA bench evidence

| Firmware | XML-RPC and PCIC | Vision Assistant 2.10.12.0 |
|---|---|---|
| 1.25.9509 | Identity, native configuration and program export, application editing/import, autofocus and automatic exposure, fresh trigger and correlated JPEG. Node-RED flow exercised with the real connector. | Temporary address recovery, fieldbus None and static IP verified after a normal reboot. |
| 1.33.30 | Identity, native backup and camera-side AF/AE with saved parameter readback. An official MCP client received the native correlated JPEG. | Direct update from 1.25.9509, factory reset and network reconfiguration. |

The Windows Codex client also exposed an image to its model using a
read-only snapshot of a correlated simulator acquisition. PLC integration,
power-cycle persistence and optical acceptance are separate from this bench run.
