# AL1590 firmware update through IoT Core

On 2026-12-09 one directly connected AL1590 AB was updated from **1.7.0.2
to 1.8.0.1** using its authenticated IoT Core API. The device accepted the
image, restarted automatically and subsequently reported the new production
firmware as active. The observed sequence below is specific to that model,
hardware revision, source firmware and package.

[CERT@VDE VDE-2026-158](https://certvde.com/de/advisories/VDE-2026-158/)
lists AL1590 firmware through 1.7.0.2 as affected and recommends 1.8.0.1.
The [ifm AL159x startup package](https://www.ifm.com/de/en/download/eco310_StartupPackage_AL159x)
includes an update guide specifically for an older 1.3 to 1.7 transition.
The operating manual 11620510/00 is scoped to firmware 1.2.x.y. Check the
manufacturer's instructions for the actual source and target revisions.

## Preparation and evidence

1. Establish verified HTTPS and confirm the exact device, hardware revision,
   firmware, network route, fieldbus ownership and connected loads. Use an
   approved maintenance window, stable power and one operator. Keep the
   recovery path and physical access available.
2. Record the current production and recovery systems using the discovered
   `software/swinfo` service. Capture the device tree, relevant readable
   settings, network configuration, identity and application status. Use
   separately supported backups for Node-RED flows, credentials, context and
   other user files. Record unavailable data and the tested restore scope.
3. Check package origin, exact product compatibility and update path. The
   recorded archive `Firmware_AL159x_1-8-0-1.zip` had a **locally computed**
   SHA-256 `78efc5f421d9a7b0edbf1f4b6a8b67c79cd626b2e945bb16f0b2097d36718789`.
   Its contained SWU was 342,105,600 bytes with locally computed SHA-256
   `28db450a2f1b224eaa40cd107342921bb623d2718d94170e39a0f9d633b7f9fd`.
   These hashes identify the retained local bytes. An independent publisher
   checksum or signature verification was not established.
4. Read the discovered `software/firmware/container/chunksize/getdata`,
   `maxsize/getdata` and `supported_formats/getdata`. The tested source
   returned 1,048,576 bytes, 819,027,968 bytes and `["swu"]`, respectively.
   Compare the actual image size to the reported maximum and discover all
   required services on the target before sending data.
5. Keep credentials in protected process-scoped references. The tested
   `POST /api` requests used the IoT Core JSON envelope and separately
   base64-encoded user and password fields over verified HTTPS. Keep a private
   journal of identity, package identity, acknowledgements and recovery
   decisions without logging credentials or image data.

The package's `sw-description` identifies firmware 1.8.0.1. Static inspection
of its bundled installation script found an exception for an existing 1.7
installation moving to 1.8 when the service pin is inactive. This predicts
preservation for that specific branch and does not establish preservation for
other version transitions.

## Verified online transfer

Use the full service addresses discovered in the target tree. The paths below
are suffixes relative to the device's discovered root:

1. Send `software/firmware/container/start_stream_set` with
   `data: {"size": <image byte count>}`. The tested firmware accepted the
   numeric size and returned HTTP 200 / IoT 200.
2. Send each consecutive image fragment to
   `software/firmware/container/stream_set` with
   `data: {"value": "<base64 fragment>"}`. Respect the device-reported
   chunk size and check both HTTP status and IoT result for every fragment.
   The test sent 327 fragments, including the shorter final fragment, with
   IoT 200 for each accepted request.
3. After the whole image is acknowledged, invoke
   `software/firmware/install` once with no `data` field. The unit returned
   HTTP 200 / IoT 200 and `data.waittime: 120000`. That acknowledgement
   starts installation. Verify the resulting device state independently.
4. Allow the device to restart and reconnect using the enrolled identity and
   certificate. During the observed restart, management requests timed out
   and then briefly received connection refusal. Poll bounded read-only
   status checks. Confirm the exact model and identity, operating state,
   firmware version and active ProductionSystem from `software/swinfo`.
   The test observed operating state `2`, production firmware `1.8.0.1`
   active and recovery system `1.0.1.0` inactive.
5. Re-read the retained network, security, service and application settings
   and compare them to the pre-update snapshot. Check authentication using
   the protected local credential. Report changes and inaccessible values.

An interrupted or ambiguous stream or install response requires state inspection.
Do not automatically resend a fragment, restart the stream or repeat
`install`; its last outcome may already have taken effect. The previous
device exposed no installation-progress data service in its discovered
firmware tree, so an accepted installation reply alone cannot prove completion.

The trial retained the same HTTPS identity, account access, network address,
read-back network values and stopped Node-RED state. It recorded 150 readable
values before the upgrade. Thirty-two sensor-dependent values returned 503
with the eight IO-Link ports disconnected. On 1.8.0.1 five network properties
retained their values but their original tree locations no longer exposed
`setdata`. A green LED value changed textual representation while retaining
the same color. Node-RED reported version 5.0.9 after the update. A read-only
snapshot is not a full restorable device backup.

## Physical recovery fallback

The online 1.7.0.2 to 1.8.0.1 test needed no physical intervention. The
AL1590 operating instructions 11620510/00 §10.3 describe a separate hardware
recovery route for the manual's firmware scope. With power removed, the
operator applies 24 V DC to the reserved recovery pin 5 of port X8 while
powering the device. After the recovery firmware update the pin is
disconnected and the device restarted. That manual states that overwriting
firmware through recovery deletes user data and returns the device to its
delivery state. Verify the applicable revision, electrical connections and
restore plan before using it. This fallback was not used in the online trial.
[Operating instructions, recovery section](https://www.manualzz.com/doc/86861895/ifm-al1590-io-link-master-operating-instructions).
