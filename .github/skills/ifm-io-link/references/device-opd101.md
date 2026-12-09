# IFM OPD101 verified profile

Identity: vendor 310, device 1261 (`0x0004ED`), product OPD101. Exact IODD: release 2021-11-22, document `V1.3.69.105985`; IO-Link 1.1, COM3, 160-bit PDIn and 8-bit PDOut.

## PDIn and MDC scale

Each 32-bit Measurement Data Channel (MDC) block contains a 16-bit signed measurement, a signed 8-bit decimal scale exponent and an option byte. The final byte is the combined device/status signals. The scale bytes are **not reserved**.

| Measurement | value offset | scale offset | Display |
|---|---:|---:|---|
| Matching value | 144 | 136 | % |
| Profile condition | 112 | 104 | % |
| Object height | 80 | 72 | mm |
| Displacement X | 48 | 40 | mm |
| Displacement Z | 16 | 8 | mm |

Compute `raw × 10^scale` in the MDC base unit, then convert to display unit. Thus raw `500`, scale `-5`, base `m` is `0.005 m = 5.00 mm`. Raw `0x7FFC` is NoData for dimensional measurements and is recognized before scaling.

Verified example:

```text
005A0000005F000001F4FB00FF06FB00007DFB02
90 %, 95 %, 5.00 mm, -2.50 mm, 1.25 mm, profile-ready=true
```

PDOut: profile selection offset 4/length 4, trigger bit 3, laser-disable bit 0. It is a control output and may be fieldbus-owned.

## Variables and commands

The profile includes BLOB ID index 49, mode 684, actual variables 2201–2204 and 2207–2209, plus 96-bit statistics records 2220–2229 with three signed 32-bit members. Indices 2205 and 2206 are not invented because they are absent from the exact IODD.

Verified System Commands include transfer 1–6, factory restore 130, teach/read/reset 208–220, flash 222/223, delete profile 230–239 and test events 240–243. Use the dedicated allowlisted `system-command` operation.

## BLOB boundary

Smart Sensor Profile/BLOB 1.2.1 defines generic transfer behavior, but the available primary source does not define the content of the OPD101 352-point dataset. High-resolution OPD101 BLOB content remains unsupported.

A 20-byte frame can be classified as OPD101 PDIn. A 32-byte capture is reported only as `possible_opd100_style_frame`; type/number from its last byte is `derived`, not an OPD101 protocol claim.

The open `ifm/python-opd100-example` 32-byte/24-frame algorithm is verified only for device IDs 1260 and 1276. The decoder refuses OPD101 device ID 1261. A Siemens PLC view may reorder bytes/words; verify against the raw 20-byte stream before applying any swap.

## Configuration figures checked offline

Operating instructions `11455580/00`, PDF 25, figure `FIG-OPERATING-INSTRUCTIONS-OPD101-21EAE3C0440F-P0025-F01`, shows separate menu rows for `Trigger source` (`HW` or `PDOUT`) and `Profile source select` (`local` or `PDOut`). `Trigger Mode` (`CONT` or `TRIG`) is a third row. Keep those selectors separate when diagnosing active profile and image triggering.

Software manual `11428150/00`, Vision Assistant 2.3.28, PDF 15, figure `FIG-SOFTWARE-MANUAL-OPD101-2FFC098979F0-P0015-F01`, identifies navigation (callout 1), main profile area (2) and status bar (3). The window title in this example contains E3D300 and sample versions. Use the illustration as software navigation evidence. Use the OPD101 manual and exact IODD for its hardware and firmware contracts.
