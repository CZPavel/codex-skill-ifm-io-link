# Protocol selection

| Interface | Prefer when | Main cautions |
|---|---|---|
| IFM IoT Core REST/JSON | Direct master/device reads, diagnostics, ISDU and custom apps | Firmware-specific tree, polling load, TLS/auth |
| IO-Link JSON REST/MQTT | Vendor-neutral vertical integration using the current JSON mapping | Verify implemented specification version |
| MQTT | Event/stream distribution to edge, broker or moneo | Topic version, QoS, retained state, broker security |
| moneo REST | Querying topology and historical/process data already normalized by moneo | PAT rights, pagination, rate limits |
| OPC UA | Semantic, browsable cross-vendor OT/IT integration | Certificate lifecycle, namespace/model versions |
| PROFINET | Deterministic PLC cyclic I/O for the AL1304/AL1306 family | GSDML revision, slot/module mapping, PLC ownership |
| EtherNet/IP | CIP-based PLC integration on matching master models | EDS/assembly instances and byte ordering |
| EtherCAT | Fast cyclic control on matching master models | ESI revision and process image mapping |
| Modbus TCP | Simple register-based integration on matching master models | Vendor register map, word/byte order, weak semantics |

IO-Link itself is point-to-point sensor/actuator communication standardized by IEC 61131-9, not a fieldbus. The master bridges it to fieldbus and/or IT interfaces.

Do not generate PLC mappings from an IODD alone. Use the exact master GSDML/EDS/ESI/register manual plus the selected device's IODD and the engineering tool's resulting process image.

The IO-Link Community's current downloads include Interface/System and IODD V1.1.5, JSON Integration with OpenAPI/AsyncAPI, OPC UA Companion, profiles and security guidance: `https://io-link.com/downloads`.
