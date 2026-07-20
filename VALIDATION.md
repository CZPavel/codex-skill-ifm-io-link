# Validation

The automated suite is offline. It uses a synthetic MIT-licensed IODD, golden process-data vectors, a loopback IFM IoT Core mock and mocked moneo HTTPS responses.

Covered:

- IODD XML and ZIP inspection, identity, variables, events, enums and invalid values.
- LSB-based offsets, signed non-byte-aligned fields, scaling and strict length checks.
- O1D110, OPD101 and both DV2131 operating-mode maps.
- IFM REST success, service error, invalid JSON, identity gate, dry-run and backup.
- moneo Bearer authentication, query generation and 429 retry.
- OPD100 24-frame offline assembly and sequence validation.
- Absence of vendor binaries, private addresses and credential-like data from the skill bundle.

Not automated:

- Live master or sensor connectivity.
- PLC/fieldbus ownership behavior.
- Firmware-specific authentication and TLS setup.
- OPD101 high-resolution BLOB reassembly.

These require exact hardware, firmware, an isolated maintenance window and separate approval.
