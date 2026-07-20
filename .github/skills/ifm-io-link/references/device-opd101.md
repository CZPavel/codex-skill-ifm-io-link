# IFM OPD101 verified profile

Identity: vendor ID 310, device ID 1261 (`0x0004ED`), product OPD101. IODD release 2021-11-22, document V1.3.69.105985. IO-Link 1.1, COM3, 160-bit PDIn and 8-bit PDOut.

## PDIn

| Field | bitOffset | Bits | Type | Scale |
|---|---:|---:|---|---|
| Matching value | 144 | 16 | signed | 1 % |
| Profile condition | 112 | 16 | signed | 1 % |
| Object height | 80 | 16 | signed | 0.01 mm |
| Displacement X | 48 | 16 | signed | 0.01 mm |
| Displacement Z | 16 | 16 | signed | 0.01 mm |
| Device status | 4 | 4 | enum | raw |
| S3, S2, profile ready, S1 | 3..0 | Boolean | raw |

Raw `32764` is NoData for the three dimensional measurements. The scale bytes visible in the full telegram are reserved outside the IODD RecordItems; verify their expected value rather than decoding them as additional measurements.

PDOut contains profile selection at offset 4, trigger at bit 3 and laser disable at bit 0. PDOut can control the device and is never read-only.

## BLOB and high-resolution profile boundary

OPD101 advertises BLOB and 352 high-resolution points, but this corpus does not contain the separate, complete OPD101 packet protocol. Do not apply the 32-byte frame algorithm from `ifm/python-opd100-example` to OPD101 device ID 1261.

`scripts/opd_profile_frames.py` is deliberately limited to the official OPD100 example device IDs 1260 and 1276 and only decodes previously captured frames. It never writes PDOut. Obtain and verify the OPD101-specific protocol before extending support.

Teach, profile delete, statistics reset, store and factory reset System Commands are persistent or destructive mutations.
