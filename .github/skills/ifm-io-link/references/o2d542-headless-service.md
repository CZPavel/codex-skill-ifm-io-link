# O2D542 service without Vision Assistant

The bench target is O2D542 AA, device type `1:320`, firmware `1.33.30`.
Use an isolated lab segment and pin the article, MAC and firmware. Take a
native export, verify its ZIP CRC and retain it off the device. Check the
address that will be reachable after a network change or factory reset.
Run one operation at a time. After a lost reply, read back state before
sending another mutation.

## Static IPv4 through the live XML-RPC edit object

The local device HTTP page under `/api/rpc/v1/com.ifm.efector/`
advertises object methods. Create an authenticated XML-RPC session and
select edit mode with `setOperatingMode(1)`. The verified method is on
`session_<id>/edit/device/network/`.

1. Read `getAllParameters()` and retain the current address, mask,
   gateway, DHCP setting and MAC. Confirm an unused address on the
   directly attached network. Check discovery and the neighbor table.
2. Stage the approved settings with `setParameter(name, value)`. The
   parameter names are `StaticIPv4Address`, `StaticIPv4SubNetMask`,
   `StaticIPv4Gateway` and `UseDHCP`. Values are XML-RPC strings.
   Read the staged values before saving.
3. Call `saveAndActivateConfig()` once. The receiver can switch IP before
   returning an XML-RPC response, as seen in the live test. Discover the
   same MAC at the intended address and establish a new TCP 80 session.
   Close the edit session on the new address if it remains valid. A reboot
   also ends the session. Capture any cleanup error.
4. Perform a normal `reboot(0)`. Recheck the same MAC, address, mask,
   gateway, DHCP state and application list from a new connection.

The bench test changed the static IPv4 address on the same subnet and
verified persistence after a normal reboot. The earlier factory network
used a different subnet, which requires a separate route before this
unicast XML-RPC method can be called.

## Disable PROFINET through XML-RPC

On this firmware, the authenticated `session_<id>/edit/device/` object
advertises `setParameter`, `getAllParameterLimits` and `save`. Inspect
`EthernetFieldBus` and confirm the alternatives advertised by the device.
The tested O2D542 AA reports `0` for None and `2` for PROFINET. Set the
parameter with the string `"0"`, read the staged value, then call
`save()`. Leave edit mode and close the session. Read the value on the
Main API and verify it again after `reboot(0)`.

The test recorded an actual saved transition `2 → 0` and verified `0`
after a normal reboot. PLC connection and operation in mode `2` were
outside the bench test.

## Factory reset and temporary IPv4 recovery

The live edit object advertises `com.ifm.efector.Edit.factoryReset()`
with no input arguments. Open the authenticated session, enter edit mode
and call `factoryReset()` once on `session_<id>/edit/`. Native copies
must be outside the camera and its attached storage. The reset can clear
camera storage along with saved device configuration and applications.

The bench test checked removal of a nondefault device description,
restoration of factory network settings and an empty application list.
Discovery on the lab NIC found the same MAC at the address and mask in
the [O2D542 data sheet, Factory settings](https://media.ifm.com/dam/0347fc1a-4eec-406f-b663-8213d8ab6b06/Original/O2D542-01_EN-GB.pdf#page=3).
Use a lab NIC in the factory subnet, or temporarily assign an address
in the lab subnet before setting the permanent network values above.

The temporary assignment below was established from the installed
Vision Assistant 2.10.12.0 discovery client and tested directly against
O2D542 AA firmware 1.33.30 with the GUI closed. This is a
version-specific vendor discovery packet.

1. Use UDP discovery on the directly attached lab NIC. Confirm the
   expected model, exact MAC and old address. Check the proposed
   temporary IP is free in the workstation's lab subnet.
2. Bind a UDP socket explicitly to the lab IPv4 address and UDP 3321,
   enable broadcast and send a single 20-byte datagram to
   `255.255.255.255:3321`. All multi-byte fields are in network order.

   | Byte offset | Content |
   |---|---|
   | 0–3 | `0x1020EFCE` |
   | 4–5 | Local UDP socket port, `3321` in the bench test |
   | 6–7 | Zero |
   | 8–11 | Desired temporary IPv4 address as four octets |
   | 12–13 | Zero |
   | 14–19 | Exact six bytes of the camera MAC |

3. Use a new TCP 80 session at the temporary address. Verify MAC, article,
   firmware and `IPAddressConfig="3"`. Discovery and PCIC may still
   report the stored address. Read the stored values through
   `edit/device/network/getAllParameters` and verify the distinction
   before proceeding.
4. Stage and activate the intended final IPv4 settings in the network
   object, then reboot normally. Confirm the final address, static mode
   `IPAddressConfig="0"`, exact identity and an empty application
   inventory. Saving may invalidate the edit session. Verify mode and
   actual state before any further mutation.

## Firmware through the vendor recovery API

The vendor SDK includes a headless updater. The laboratory procedure used
its API sequence with bounded polling on a single camera and separately
verified the backup and package. Use the vendor SWU for the exact hardware.
Check the source, hash, article/device type, applicable hardware revision
and upgrade path before starting. Use a persistent IPv4 address and ensure
the workstation can reach it on the lab NIC.

1. In productive mode verify the target over XML-RPC at TCP 80. The vendor
   SDK example uses an HTTP POST on the Main API with `method=reboot` and
   `params=[1]` to enter recovery. The SDK's general `reboot(0)` method
   is for normal reboot.
2. Rediscover the same MAC and wait for recovery HTTP on TCP 8080. The
   tested unit advertised `golden` in discovery while running recovery.
   `GET /getstatus.json` reports `Status`, `Msg` and `Error`. Start an
   upload only in idle recovery (`Status=0`, `Error=0`). Bind to the lab
   source address on hosts with overlapping interfaces.
3. POST the verified SWU once to `/handle_post_request` as
   `application/octet-stream` with `X_FILENAME` and content length.
   Observe the installer with read-only status polling. The recovery
   accepted the signature and exact hardware tuple. Terminal success is
   `Status=3`, `Error=0`, with the success message. An upload response
   alone proves only transport. If status cannot be established, inspect
   the active mode and state before any further upload or restart.
4. After terminal success, POST `/reboot_to_live` on TCP 8080 and allow
   time for the firmware to initialize. Open a new connection to port 80
   and confirm MAC, article, actual firmware, persistent address and
   application inventory. PCIC on the saved port supplies an independent
   communication and error check.

The headless bench test reinstalled the same signed `1.33.30` image. The
earlier `1.25.9509 → 1.33.30` was verified through Vision Assistant.
Observe the actual installed version when a newer image is used.

[Vendor headless updater source](https://github.com/ifm/o2x5xx-python/blob/52530462298bd56ea98a4523b189cb5ff03681c7/examples/O2X5xx/update_scripts/o2x5xx_multi_fw_updater.py)
