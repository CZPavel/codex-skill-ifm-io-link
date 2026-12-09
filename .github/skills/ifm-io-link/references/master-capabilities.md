# Master capability profiles

`master-al1304.json` and `master-al1590.json` follow
`master-capabilities.schema.json`. Each entry binds model, firmware/document scope,
interface, evidence locator, verification status, actual test and limits.
They are advisory metadata, not client path allowlists or sensor process maps.

Statuses are `documented`, `static_source`, `simulated`, `runtime_verified`,
`unsupported_by_evidence`, `unknown`. Unsupported by evidence means a claim has
not been established; it is not proof that the hardware cannot implement it.
The runtime entries summarize the 2026-12-08 and 2026-12-09 local read-only observations. Private
captures and exact target identities remain outside the publishable skill.

AL1304 has bounded identity/tree/ISDU observations; no valid measurement or
cyclic mailbox was established. AL1590 `/getidentity` was reachable, but secured
tree access was denied. The 2026-12-09 HTTPS read could not verify the issuer.
Its firmware remains unknown. Use [the directional AL1590 reference](master-al1590-profinet.md)
for the controller Input and Output paths. OPC UA, MQTT and Node-RED
are documentation scope only. Never transfer an AL1304 endpoint, security feature,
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
