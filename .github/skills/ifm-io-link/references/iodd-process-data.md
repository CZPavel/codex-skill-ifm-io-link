# IODD model and process-data rules

## Selection

Match `vendorId`, `deviceId`, exact `DeviceVariant`, IO-Link revision and release date. Structure comes from the main IODevice XML; localized ExternalTextDocument files supply text only. A standalone localization must have its matching sibling main XML.

For a ZIP with multiple main IODDs or variants, do not guess:

```powershell
python scripts/inspect_iodd.py package.zip --entry path/to/main.xml
python scripts/inspect_iodd.py package.zip --product-id EXACT-ID --language de
python scripts/inspect_iodd.py package.zip --all --output profiles.json
```

The resolver handles `DatatypeRef`, `RecordItem`, nested records, `RecordItemRef`, `VariableRef`, access rights, ranges, enums, special values, variant lengths and sibling `Condition` elements. Unknown datatypes remain explicit rather than being coerced.

## Conditional process maps

Read the selector ISDU given by the map condition. Select with an exact ID or resolved value:

```powershell
python scripts/decode_process_data.py profiles.json DV2131 0101 --mode-value V_OperatingMode=0
```

If no single map is proven, decoding fails and reports the required index/subindex.

## Engineering interpretation

Special values are checked against raw data before scaling. Interpretation statuses are:

- `resolved`, `special_value`, `enum`;
- `raw_only`, `unresolved_scale`, `unresolved_unit`;
- `unmapped_enum`, `unsupported_datatype`.

`linear` applies `raw × gradient + offset`. `decimal_exponent` applies the signed scale byte as `raw × 10^scale` in the base unit, then converts to the declared display unit. Missing evidence never implies `scale=1`; a numeric measurement with unresolved scaling returns `value: null`.

The decoder accepts schema 1.0.0 profiles with legacy flat `scale`, but all newly generated/bundled profiles use 1.1.0 engineering metadata and source IDs.

## ISDU

Use exact index, subindex, datatype, fixed/bit length and access rights. Binary values are fixed-width hex, not decimal ASCII unless the datatype is String. System Command is write-only index 2/subindex 0 and uses the dedicated guarded operation.

See `byte-order.md` for bit and transport order.
