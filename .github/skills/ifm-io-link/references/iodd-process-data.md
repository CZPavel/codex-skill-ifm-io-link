# IODD and process-data rules

## IODD selection

Match `vendorId`, `deviceId`, product variant, IO-Link revision and release date. Prefer the non-localized main XML for structure and the requested language file for text. Validate the package with the current IO-Link checker when conformance is material.

An IODD describes identity, communication properties, conditional PD variants, variables, datatypes, value ranges, units, scaling, access rights, events, profiles and menus. It does not prove that the live device or master uses the expected firmware behavior.

## Bit offsets

IODD `bitOffset` is counted from the least-significant end of the complete process record. For a field of `field_bits` in `record_bits`:

```text
start_bit_from_msb = record_bits - bitOffset - field_bits
start_byte_from_msb = start_bit_from_msb / 8
```

For decoding a big-endian integer made from the complete record:

```text
unsigned = (record >> bitOffset) & ((1 << field_bits) - 1)
```

For signed two's complement:

```text
signed = unsigned - (1 << field_bits) if unsigned >= (1 << (field_bits - 1)) else unsigned
```

Do not byte-swap an IFM IoT Core hex string unless a verified transport layer has reordered it.

## Scale and special values

Apply special-value recognition to the raw integer before scaling. Preserve raw, engineering value, unit and status separately. Enumerated states are labels, not invalid measurements. Reserved bits must be ignored and preserved when editing a complete PDOut word.

## ISDU

Use index, subindex, datatype, bit/fixed length and access rights from the exact IODD. Numeric values are fixed-width binary bytes encoded as hex; do not encode decimal characters as ASCII unless the datatype is `StringT`. A System Command is index 2/subindex 0 and is write-only.

## Generic parser

`scripts/inspect_iodd.py` accepts XML or a ZIP with one non-localized IODD. It emits the schema in `device-profile.schema.json`. Review conditional process variants manually because their active condition can depend on an ISDU operating-mode variable.
