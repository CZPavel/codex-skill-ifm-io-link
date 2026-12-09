# AL1590 control and monitoring coverage

The hardware evidence covers one AL1590 AB on firmware `1.8.0.1`, tested
on 2026-12-09 with a direct PC–XI1 connection and disconnected fieldbus
and IO-Link devices. [Product datasheet](https://media.ifm.com/dam/f2ee828d-df9d-4350-bf67-36b95691bcd1/Original/AL1590-00_EN-GB.pdf).

## What is available

| Area | Tested or available on this unit | Acceptance boundary |
|---|---|---|
| Management | Verified HTTPS, exact identity and firmware, authenticated IoT Core tree, health snapshot, scoped configuration export. | Application Tag write and restore were tested on `1.7.0.2`. The current guarded write scope retains that firmware limit. |
| Firmware | Online BLOB upgrade `1.7.0.2 → 1.8.0.1`, automatic restart, active firmware and retained settings verified. | See [firmware update and recovery](al1590-firmware.md). Five IPv4 properties on their original tree paths retain read access and values on `1.8.0.1`; those locations no longer expose `setdata`. |
| Embedded logic | Node-RED `5.0.9`: start/stop, TLS and token login, inventory, export, revision-aware deploy, synthetic HTTP result `42), rollback and token revocation. | Empty starting flow configuration. Handling nonempty flow backups, stored credentials/context and persistence through a power-cycle await hardware evidence. |
| IO-Link | Eight ports, four Class A and four Class B in the datasheet. Live port mode, device status and port-event reads. The tree advertises cycle settings, validation, data storage, IODD interpretation, PDIn/PDOut and ISDU. | Real sensor measurements and writes, power switching, digital I/O actuation and fail-safe behavior need a suitable device or load and an approved test. The connector keeps its guarded write scope. |
| Fieldbus | Live EtherNet/IP selection and disconnected controller state. PROFINET and EtherNet/IP are manufacturer-documented choices. | Active controller ownership, cyclic integration and PC–PLC mailbox behavior remain open. See [PLC direction and mapping](master-al1590-profinet.md). |
| Other IIoT and services | Live statuses for MQTT client, MQTT command channel, OPC UA, NTP, Avahi and Node-RED. The tree advertises service lifecycle and diagnostics, including journal collection. | Native MQTT and OPC UA services were stopped. A broker, OPC UA client, notifications/subscriptions, journal download and external storage were outside the trial. |

## Passive master snapshot from CLI, Python or MCP

```powershell
ifmctl --config targets.json --target al1590-lab --json diagnostics
```

In Python use `ConnectorService.execute("diagnostics", "al1590-lab")`.
The MCP equivalent is `ifm_diagnostics`. Read `data.health_snapshot` for
discovered batched reads under the configured AL1590 identity. Each sample has
the IoT result code, the returned value or null, the device timestamp and
host receive time. Use the timestamps of each batch for collection because
the snapshot spans multiple requests. Unavailable device data is distinct
from an unadvertised resource or a transport error.

| Layer | What the live read showed |
|---|---|
| Master state | `devicestatus/operatingstate = 2` (OPERATING), operating hours `48`. |
| Heat | CPU 38 °C, eMMC 34 °C, 5 V circuit 32.5 °C, board 33 °C. |
| Electrical | 24,070 mV, observed 152–173 mA in two captures. US and UA supply supervision were both `0` (OK). Use the advertised unit values. |
| Fieldbus and ports | EtherNet/IP selected, controller disconnected. Port state and last event were readable; all eight PDIn reads returned `503` with the devices disconnected. |
| Services | MQTT client, MQTT command channel, OPC UA and Node-RED reported stopped after the test; NTP and Avahi running. The device reported a 2023 time during a 2026 capture. |

The master data are sufficient for an availability and health view with
external timestamping, polling history and alerting. Keep per-signal
quality and last success time. A non-200 or absent value must never be
converted to zero. A running NTP status alone does not establish synchronized
device time. PLC process health, sensor measurements and system-wide
availability require those sources and a historian or monitoring service.
The hardware trial recorded snapshots rather than continuous history.

## Node-RED runtime and application monitoring

During the authorized 5.0.9 run, authenticated HTTPS `GET /flows/state`
returned 200 with `state: start`. `GET /diagnostics` returned a basic
report with Node.js version and process memory, OS uptime/free memory/load
average, and runtime version and flow state. Keep raw diagnostic reports
private because settings and system details may be included. Treat load
average separately from CPU percentage, and distinguish operating-system
uptime from lifetime master operating hours. These Admin endpoints are
available while the runtime runs and the respective features are enabled.
[Node-RED Admin methods](https://nodered.org/docs/api/admin/methods/) ·
[Node-RED diagnostics](https://nodered.org/docs/api/admin/methods/get/diagnostics/).

Flow configuration and runtime readiness do not measure throughput or
application correctness. The test did a separate HTTPS sample request.
For long-term monitoring, a supervisor on the PC can poll device state even
when Node-RED is stopped, test a defined application health endpoint while
it runs and capture failures from outside the device. Application counters,
message and fault history, latency and alarm thresholds require a flow or
external collector. No collector was left running.
