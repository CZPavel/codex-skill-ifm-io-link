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

CI runs Python 3.11, 3.12, 3.13 and 3.14 with current Actions v7.

Not automated:

- live master/sensor connectivity and PLC ownership behavior;
- firmware-specific endpoint/authentication differences;
- OPD101 high-resolution BLOB dataset content.

Those require exact hardware/firmware, an isolated maintenance window and separate approval. Unsupported OPD101 BLOB content does not block safe 160-bit PDIn decoding.
