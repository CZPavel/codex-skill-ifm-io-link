# AL1590 lab evidence: HTTPS, Node-RED, and PROFINET

## Runtime record (one AL1590, 2026-12-09)

The unit was identified as AL1590 with firmware **1.7.0.2** by authenticated IoT Core reads of `/deviceinfo/swrevision/getdata` and `/software/firmware/version/getdata`. HTTP and IoT result codes were both 200. This is one lab unit, not a claim for all AL1590 revisions. Its timestamps in IoT records were from 2023 while PC observation was in 2026; treat those timestamps as stale/incorrect device time, not fresh sample time. Source: sanitized facts from an authorized local capture (not distributed), `authenticated-readback.json`, these two locators and `application/node-red/{status,version}/getdata`.

The same AL1590 AB was then updated online to **1.8.0.1** and retested
with Node-RED **5.0.9**. The fieldbus remained EtherNet/IP with no active
controller. [Firmware procedure](al1590-firmware.md) ·
[Post-upgrade Node-RED](al1590-automation.md) ·
[Monitoring and control coverage](master-al1590-monitoring.md).

### TLS and first login

- IFM's updated first-setup guide is for FW 1.7.0.2 (2026-07-24 deck). Slide 6 says to connect with `https://<IP-address>` or `https://ifm-al1590-<serial-number>` (serial is on the unit label), with DHCP and link-local fallback. Slides 8–9 describe initial login and required default-password replacement. Slide 14 identifies System Settings controls for Security, Node-RED, NTP and system time, and warns that device time resets after power loss and affects certificate validity. Static source: `AL159x_First_Setup_updated.zip`, SHA-256 `b707538c8ef0b6b0e9578495c5462ca07de88287295b6c7968a49e9341506f91`, slides 6, 8–9, 14.
- The diagnostic handshake recorded a missing trusted issuer and a name mismatch when connected by IP. The current IPv4 address is absent from the certificate SAN, which lists two names derived from the serial. Certificate dates were valid at the PC. The bounded client used the SAN name and trusted the independently checked leaf for this target while retaining hostname and validity checks. HTTPS GET `/getidentity` and `/` returned 200 over TLS 1.3.
- The initial identity indicated `passwordstatus=must_change`. Authorized onboarding verified the target security subtree in `/gettree`, then used `POST /api` with IoT JSON `auth.user` and `auth.passwd` (each base64 encoded separately) and the tree-discovered `security/password/setdata` service with the new password encoded in `data.value`. A new authenticated `/gettree` and reads succeeded afterward. Do not reuse the sample credential strings or publish the password. Keep the credential in a protected local store.
- Direct HTTPS GET and the vendor JSON API are distinct contracts: GET `/getidentity` is an unauthenticated identity read in this tested configuration; authenticated operations use POST `/api` with an IoT Core JSON envelope. The base64 fields are encoding, not encryption; TLS remains required. Do not infer HTTP Basic or Bearer authentication from this JSON scheme.
- Earlier first-setup package for FW 1.3.2.1 (outer V1.1, internal V1.0) presents HTTP enablement as an option and says to change credentials for HTTPS (slides 13–14). Do not transpose it onto FW 1.7.0.2 or enable HTTP to repair TLS. Package version, guide firmware scope, GSDML package label and installed firmware are separate facts.

### Application/service contracts

- The lab used a direct link to XI1, with fieldbus and X1–X8 disconnected. The authenticated IoT Core `/application/node-red/status/{start,stop}` calls returned HTTP 200 / IoT 200 and achieved `stopped → running → stopped`. Version readback was **4.1.4-22** on IoT Core and **4.1.4** in the Node-RED Admin API.
- On the observed 1.7.0.2 device, the Admin and test application endpoints used the pinned hostname certificate over **HTTPS TCP 1880**. Admin reads required a Bearer token. The older operating manual 11620510/00 (03/2025, FW 1.2.x.y), PDF p.133 §9.3.17.3, gives an HTTP URL for its own firmware scope. See the [verified sequence](al1590-automation.md).
- The physical unit returned an empty initial flow configuration, accepted the synthetic flow over Admin API v2, and returned HTTP 200 with result `42`. Rollback restored the empty flow list and original revision. The application returned 404, the revoked token returned 401, and TCP 1880 stopped accepting connections after the runtime was stopped.
- The IFM Node-RED V1.1 startup ZIP contains sample flows internally labeled V1.0. Static review found fixed lab addresses, embedded credential literals and write-capable injects for port modes, outputs/PDO, acyclic IO-Link data and device services/settings. Some MQTT flows need broker settings. Do not bulk import or execute. Inspect every flow, config node and nested function before any future start/deploy. A sample is not evidence that MQTT or OPC UA is enabled or that a corresponding Node-RED node is installed.
- On the observed unit, IoT read timestamps were stale relative to PC observation. An HTTP 200 or IoT service code 200 confirms request handling, not that a process sample is current. Record PC observation time separately and validate sample freshness/quality from the documented source fields.

| Area | Observed on this AL1590 | Open |
|---|---|---|
| Identity and diagnostics | Hardware AB, firmware 1.7.0.2, HTTPS and authenticated catalog with 680 services. NTP and Avahi running. Master time reported 2023 in December 2026. | NTP synchronization, persistence across power-cycle. |
| Master configuration and backup | Exact Application Tag baseline `null`, one tagged write and readback, then restoration to `null` through the shared CLI. Both writes returned IoT 200. Scoped prior-value backup retained. | Full device export/restore, arbitrary config writes. |
| Fieldbus | Live enum maps value 2 to EtherNet/IP. Controller status 0 mapped to Disconnected. | Mode transitions, active PROFINET controller and cyclic data. |
| IO-Link and IODD | All eight ports reported mode 3 (IO-Link). Built-in IODD inventory read. | Sensor PDIn/ISDU, device events, IODD transfer, storage and fail-safe writes. |
| Protocol and services | Both HTTP services reported running. MQTT Client, MQTT Command Channel and OPC UA reported stopped. Embedded Node-RED start, Bearer login, deploy, execution, rollback and stop verified. | Any MQTT broker, OPC UA session or callbacks. Node-RED persistence across power-cycle and restoration of nonempty flows or stored credentials. |
| Device security and updates | Authorized initial password replacement, verified TLS with target pin. Firmware, restart and recovery services advertised. | Certificate replacement and firmware update/rollback. |

The [IoT Core public SDK and protocol source](https://github.com/ifm/iot-core)
defines 230 (reboot), 232 (modified) and 902 (password change). The Application
Tag trial returned 200. The additional codes are covered offline by the connector.
No separate product-specific SDL was identified in the checked material.
[CERT@VDE VDE-2026-158](https://certvde.com/de/advisories/VDE-2026-158/) lists
`1.8.0.1` for remediation. That version was subsequently installed and verified on the lab unit.

## PC ↔ PROFINET direction matrix

Input/Output here are named from the PROFINET IO Controller's perspective. Whole PC–PLC bridge remains **not proven**.

| Direction | Source-backed path | Evidence status and remaining contract |
| --- | --- | --- |
| IO-Link device → AL1590 → PLC Inputs | Device produces PDI; configured AL1590 port submodule maps PDI to the controller Input area. For `IDS_IO-Link_2I_2O`, Input is 3 B: PDI bytes 0–1, PQI byte 2; PQI bit 7 is PQ. | Documented in manual 11620510/00, FW 1.2.x.y, PDF pp. 236–239 and GSDML V2.43. No live PLC/AR test in this lab. |
| PC → AL1590 IoT → PLC Inputs (arbitrary bytes/mailbox) | No PC writer to cyclic PLC Input PDI/mailbox was found in the checked manual or reachable module definitions. IoT `pdin` is read-only. IoT `pdout` writes a different port-output object; it is not a PLC Input writer. | **Not established** by manual PDF pp. 67, 117–118 or the exact GSDML V2.43 package. No mailbox, memory area, owner or offset may be inferred. The negative GSDML finding is scoped to that revision, not every firmware/extension. |
| PLC Outputs → AL1590 port PDO → PC read | PLC owns cyclic Output bytes; `IDS_IO-Link_2I_2O` Output is 2 B for PDO. IoT `pdout/getdata` is a documented read path. | Documented path in manual PDF pp. 67, 117–118, 236 and GSDML. Whether reads follow PLC-origin values under active AR is **untested**; readback alone does not prove actuator acceptance or freshness. IoT PDO writes are restricted to operation without a fieldbus-controller connection. |

Exact GSDML source: `GSDML-V2.43-ifm-AL159x-20250804.xml`, SHA-256 `479e3fcb8125c959ec8fbaba98af10f9b5c0f7885ad9f784b284f574349997f8`; package/folder calls it 1.8.0.1. It defines separate AL1590/AL1591 DAPs. AL1590 DAP `DIM_AL1590` (`0x10201590`), 8-port module `IOLM_MODULE_8P` (`0x10500000`) at slot 1; per-port subslots 2–9; `IDS_IO-Link_2I_2O` (`0x00000203`) maps Input 3 B and Output 2 B. Use actual absolute addresses and hardware IDs from the PLC project. Neither the GSDML package label nor this static mapping establishes installed firmware or controller commissioning.

Existing offline analysis: `AL1590_PROFINET_DIRECTIONAL.md` in the local lab report (not distributed) documents the full directional matrix and proposed future PLC test. No PLC was connected and no cyclic-data test ran.

## Evidence boundary

The runtime evidence above covers one authenticated lab unit at FW 1.7.0.2 on 2026-12-09. Sensor ports, MQTT, OPC UA sessions, PLC integration, persistent Node-RED state and data freshness remain separate acceptance checks. Keep serial, MAC, IP, leaf fingerprint, credentials and raw device tree/readbacks in protected local evidence only.
