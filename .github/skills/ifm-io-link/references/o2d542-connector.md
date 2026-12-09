# O2D542 on XML-RPC and PCIC

Live scope covers O2D542 AA, firmware 1.25.9509, ifm Vision Assistant and
O2x5xx plug-in 2.10.12.0. O2D542 publishes TCP/IP and PROFINET. For other
articles, confirm the applicable part of the family programming manual.

## Recover communication

1. Run `ifmctl network-discover --interface <lab-interface-IPv4>`. Bind the
   exact model to MAC or serial and record actual IP, mask, and port. UDP
   discovery can find a device outside the subnet used for regular TCP.
2. In Vision Assistant use **Find sensor** and select the identified sensor.
   The dialog **Device in different subnet** offers a temporary address.
   Verify the proposed address against the laboratory NIC and neighbor table.
   If the first attempt times out, select **Find sensor → Manual connection →
   O2D5XX/O2D4XX/O2U5XX** and connect to the displayed temporary address.
3. Check TCP port 80 for XML-RPC and the configured PCIC port (often 50010).
   The verified unit announced 8080 in discovery but used port 80, also
   reported by PCIC `G?`.
4. **Device status → Show device details** displays article, hardware and
   firmware. **Device setup** asks to stop Run before opening. **Network**
   displays saved and temporary addresses. Active PROFINET disables persistent
   network changes in this GUI and assigns IP ownership to the PLC.
   **Interfaces** displays PCIC and fieldbus settings. Return to **Monitor**
   to resume Run, then disconnect before a scripted edit.

## Backup, edit and recovery

`application-copy --index <source> --name <label> --apply` creates a copy.
Use its actual ID and index before you activate it. `application-set` accepts
JSON `--parameters` and an `--imager-index` for imager parameters such as
`ExposureTime`. The connector reads available limits, validates, saves and
checks readback. Release the edit session before triggering. Persistent
changes create a full native export and an export for every application.

The tested RPC methods returned ZIP archives inside XML-RPC base64. They
carry a device or application JSON member and the master and reference
images of applicable programs. The connector checks ZIP CRC. Treat the
archive as a vendor format and keep it and its manifest local. An application
import, activation, re-export, image hash comparison and live trigger passed.
Full-device import needs a recovery check for its affected sections.

Image-quality settings are exposed under imager `QualityCheckConfig`.
On the tested firmware, `/schema/ParamImageFeatures.json` supplied the
fields and ranges. On a sacrificial copy the SDK workflow enables the
feature with native XML-RPC boolean true. Read the generated defaults,
change the bounded field as JSON text, validate, save and reopen. This
verified `threshold_min_brightness` on the camera. Contour/ROI editing
is tool-specific. `HWROI` is a sensor acquisition region.

## Trigger and interpret

Configure **Process Interface** trigger. Keep other trigger sources quiet.
PCIC V3 uses a ticket and byte length. `T?` gives a synchronous result.
Require exactly one additional `S?` count for a fresh result and use the
positive or negative statistics delta for OK/NOK. The adapter interprets
the verified ASCII schema's `ApplicationDecodingResult` prefix and
preserves model-specific fields raw. A rejection or timeout differs from
a fresh NOK result.

`I01?` retrieves JPEG. The image chunk header version is independent of
PCIC protocol V3. Live firmware 1.25.9509 used header v2. Result and image
counters can use independent sequences. For `image_correlated`, the adapter
brackets the trigger with image reads on the same connection and checks one
new frame, increasing device timestamp, zero image error status and one
new result. A missing prior image or ambiguous sequence cannot establish
correlation. Keep `timestamp_origin` and the raw result where auditability
matters.

## Firmware

Confirm the exact article and hardware revision, supported path from the
current firmware, stable power, compatible GUI, supported static network
and a reachable recovery path. Take native backups and use the vendor's
supported procedure. Read back the MAC, firmware, network and applications
after reboot and repeat a known trigger. Check actual device state before
repeating an upload with an uncertain outcome. The GUI advertised 1.33.30
on the tested unit. The live session covered a normal reboot and temporary
address recovery. Firmware flashing remains an independent operation.

- [O2D542-01 model datasheet](https://media.ifm.com/dam/0347fc1a-4eec-406f-b663-8213d8ab6b06/Original/O2D542-01_EN-GB.pdf)
- [IFM programming manual 11591357/00](https://cdn.automationdirect.com/static/manuals/ifm/o2x5xxprogrammingmanual.pdf), sections 3.1–3.4.
- [IFM O2D5xx startup package](https://www.ifm.com/de/en/download/efe250_Startup_Package_O2D5xx)
- [IFM O2x5xx Python SDK, frozen source](https://github.com/ifm/o2x5xx-python/tree/52530462298bd56ea98a4523b189cb5ff03681c7), particularly `source/device`, `source/rpc`, `source/pcic`, and the update example.
