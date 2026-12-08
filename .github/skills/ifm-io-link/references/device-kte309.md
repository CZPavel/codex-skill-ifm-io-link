# KTE309 touch sensor

The ifm IODD of 2025-02-06 covers KTE309 and KTE111. Both share VendorID `310` and DeviceID `1918` (`0x00077E`). Use the article number to select the correct IODD variant.

- Offline IODD extraction identifies 8-bit PDIn and 16-bit PDOut. PDIn includes device status, Dig_IN2, Dig_IN1 and SSC1. PDOut includes LED colour, LED behaviour and CSC1.
- Read the field positions, enumerations, and any conditional maps from the user's exact IODD. Decode a live frame after checking its status and length. Confirm sensor mode and output ownership before applying a change.
- Evidence `KTE309-IODD-PKG`, `KTE309-IODD-PDF`, and the `11591109/00` operating instructions. The extraction is offline. Sensor wiring, LED behaviour and live process data still require verification.

```powershell
python scripts/inspect_iodd.py IODD_KTE111_KTE309_IO-Link-11.zip --product-id KTE309 --output kte309-profile.json
```
