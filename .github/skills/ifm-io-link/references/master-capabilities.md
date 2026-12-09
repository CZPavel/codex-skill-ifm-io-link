# Master capability profiles

`master-al1304.json` and `master-al1590.json` follow
`master-capabilities.schema.json`. Each entry binds model, firmware/document scope,
interface, evidence locator, verification status, actual test and limits.
They are advisory metadata, not client path allowlists or sensor process maps.

Statuses are `documented`, `static_source`, `simulated`, `runtime_verified`,
`unsupported_by_evidence`, `unknown`. Unsupported by evidence means a claim has
not been established; it is not proof that the hardware cannot implement it.
The runtime entries summarize local observations, including an authorized AL1590
onboarding/readback on 2026-12-09. Private captures and exact target identities remain
outside the publishable skill.

AL1304 has bounded identity/tree/ISDU observations; no valid measurement or
cyclic mailbox was established. One AL1590 lab unit was authenticated and read at
FW 1.7.0.2 and after an online update to 1.8.0.1. HTTPS succeeded with strict
hostname validation and a target-specific leaf pin. A direct-XI1 test verified
Node-RED start, Bearer authentication, deploy, execution, rollback and stop on
both versions. [AL1590 health snapshots](master-al1590-monitoring.md) cover
available master telemetry. MQTT and OPC UA runtime behavior remain open. Use
[the directional AL1590 reference](master-al1590-profinet.md) for the sourced HTTPS,
application and controller Input/Output evidence. Never transfer an AL1304 endpoint, security feature,
pinout, process map or firmware claim to AL1590 or AL1306.

Practical sequence: read API identity → exact master identity → discover selected
port → sensor identity/IODD → raw read and validity → decode. For PowerShell/Python,
use the canonical CLI examples. For Node-RED, export existing flows before designing
an isolated flow, use discovered service paths and keep credentials outside exports.
For PLC, select the exact GSDML DAP/revision; parse, TIA import, compile and live
cyclic communication are separate acceptance steps. No Node-RED/PLC write is implied.

Broader vision/3D (O2x/O3x/ifm3d), Vision Assistant and SDK support requires its own
exact product/version source and validation. A successful master read does not
validate a camera, moneo installation, broker, .NET demo or fieldbus controller.
