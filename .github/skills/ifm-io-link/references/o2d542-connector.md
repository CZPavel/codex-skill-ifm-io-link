# O2D542 on XML-RPC and PCIC

Live scope covers O2D542 AA, firmware 1.25.9509 and 1.33.30, ifm Vision Assistant and
O2x5xx plug-in 2.10.12.0. O2D542 publishes TCP/IP and PROFINET. For other
articles, confirm the applicable part of the family programming manual.

For the verified O2D542 AA 1.33.30 service path without Vision Assistant,
see [headless network, fieldbus, firmware and reset](o2d542-headless-service.md).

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

## Set a persistent address through Vision Assistant

1. On a standalone lab unit without a PLC, set **Device setup → Interfaces →
   Active fieldbus → None** and save. This menu on the tested O2D542 AA offered
   None and PROFINET. Vision Assistant may prompt for a reboot. If Network
   becomes editable immediately, the reboot can follow the network save.
2. In **Network**, turn DHCP off and set the approved static IP and mask.
   The tested GUI rejected a blank gateway and `0.0.0.0` with error `10017`.
   In an isolated segment, the run used the actual directly attached lab PC
   interface with IP forwarding disabled as the required gateway field.
   For a routed installation use the assigned gateway for that segment.
3. Save, wait for the connection to return, then perform a normal reboot.
   Verify discovery with the intended MAC and flags, and make a new XML-RPC
   connection to the configured target. `doctor --interface <lab-interface-IPv4>`
   reports the configured address, discovered address, identity and application state.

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

## Automatic focus and exposure through XML-RPC

Use an authorized copy with Process Interface trigger and disconnected
physical outputs. Check the real scene and choose a rectangular AF/AE ROI
within that application's `HWROI`. Use the intended imager and stable lighting.
Preview first and add `--apply` after inspecting the plan.

```powershell
ifmctl --config $IfmConfig --target camera --json application-auto-imager --index $AppIndex --imager-index 1 --roi '{"center_x":270,"center_y":335,"width":500,"height":420}' --min-gain 1 --max-gain 4 --saturated-ratio 0.02 --duration 90
```

The shared CLI/MCP operation runs the camera's autofocus, then automatic
exposure. It checks observed progress or changed parameters, checks the
focus candidates and exposure result, validates and reopens the saved
application. Focus is in metres, exposure in microseconds and analog gain
is a multiplier. The CLI reports the supported firmware through
`capabilities`. Use a separate explicit `trigger --image --apply` once the
application is active and optics have settled. The first shot may lack a
baseline for image correlation.

## Trigger and interpret

Configure **Process Interface** trigger. Keep other trigger sources quiet.
PCIC V3 uses a ticket and byte length. `T?` gives a synchronous result.
Require exactly one additional `S?` count for a fresh result and use the
positive or negative statistics delta for OK/NOK. The adapter interprets
the verified ASCII schema's `ApplicationDecodingResult` prefix and
preserves model-specific fields raw. A rejection or timeout differs from
a fresh NOK result.

`I01?` retrieves JPEG. The image chunk header version is independent of
PCIC protocol V3. Both verified firmware versions used header v2. Result and image
counters can use independent sequences. For `image_correlated`, the adapter
brackets the trigger with image reads on the same connection and checks one
new frame, increasing device timestamp, zero image error status and one
new result. A missing prior image or ambiguous sequence cannot establish
correlation. Keep `timestamp_origin` and the raw result where auditability
matters.
Firmware 1.33.30 returned JPEG chunks with trailing alignment zeros. MCP
removes bounded trailing alignment bytes when building the native JPEG
content. CLI JSON keeps the exact chunk bytes.

## Firmware through Vision Assistant

Confirm the exact article and hardware revision, supported path from the
current firmware, stable power, compatible GUI, supported static network
and a reachable recovery path. Take native backups and check the package
against the vendor catalog and SWU hardware manifest. On the tested O2D542 AA,
**Device setup → General → Update** accepted the O2x5xx 1.33.30 SWU and ran
the direct upgrade from 1.25.9509. The GUI exposes stages for config export,
flash and config import. Let an in-progress flash finish. In this run the
vendor recovery HTTP status responded on TCP 8080, then ports 80 and 50010
returned in normal operation. Read back the MAC, firmware, network and
applications after reboot and repeat a known trigger. Check actual device
state before any further upload if the outcome is uncertain.

## Factory reset and empty inventory through Vision Assistant

Finish all acquisitions and native exports. Confirm the scope of any storage
attached to the camera. Stop Run and choose **Device setup → General →
Factory settings → Reset**. The tested firmware 1.33.30 reset prompted for
factory settings and then reported that the network settings were reset.
Rediscover the exact MAC, use the temporary address workflow if needed, and
query `applications`. The tested reset cleared the user inventory. To
delete individual remaining applications where authorized, use
`application-delete --index <index> --apply`, using the actual ID and index
read from a fresh inventory before each deletion. Repeat the inventory
after each change because indices can move. Application deletion by itself
does not reset device settings.

Reapply only the approved static network settings, reboot normally, and use
`identity`, `applications` and `doctor` in a new connection. An empty
O2D542 can report no active application and reject application-dependent
PCIC queries. Its identity and application list remain readable.

- [O2D542-01 model datasheet](https://media.ifm.com/dam/0347fc1a-4eec-406f-b663-8213d8ab6b06/Original/O2D542-01_EN-GB.pdf)
- [IFM programming manual 11591357/00](https://cdn.automationdirect.com/static/manuals/ifm/o2x5xxprogrammingmanual.pdf), sections 3.1–3.4.
- [IFM O2D5xx startup package](https://www.ifm.com/de/en/download/efe250_Startup_Package_O2D5xx)
- [IFM O2x5xx Python SDK, frozen source](https://github.com/ifm/o2x5xx-python/tree/52530462298bd56ea98a4523b189cb5ff03681c7), particularly `source/device`, `source/rpc`, `source/pcic`, and the update example.
