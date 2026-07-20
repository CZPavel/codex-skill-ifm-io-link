# IO-Link byte and bit order

IODD `bitOffset` counts from the least-significant end of the complete process-data record. The tools parse the received hex as one big-endian integer and extract:

```text
unsigned = (record >> bitOffset) & ((1 << bitLength) - 1)
```

Apply two's-complement sign conversion at the field width, including non-byte-aligned fields. Do not reverse IFM IoT Core hex bytes by default.

## Transport boundary

- IFM IoT Core: preserve the service's hex byte order.
- PLC/GSDML: verify the configured module and PLC word/byte representation separately.
- Siemens watch tables or blocks may display word-oriented data differently from the byte stream. Treat a swap as a transport adaptation only after comparing a known frame byte-for-byte.
- Strings and octet strings require byte-aligned fields. The decoder reports unsupported data rather than guessing if alignment or encoding is unknown.

For a record of `recordBits`, a byte-aligned field begins at:

```text
startFromMsb = recordBits - bitOffset - fieldBits
startByte = startFromMsb / 8
```

Preserve unknown and reserved bits when constructing a full PDOut. Never label an unverified byte as reserved merely because it is absent from a selected field list; a profile standard may define it, as with the MDC scale exponent.
