# AL1590 PROFINET and IoT direction checks

Input means input to the PROFINET IO Controller. Output means output from the controller. Overall PC–PLC mailbox status is `not_proven`.

| Direction | Documented path | Open requirement |
| --- | --- | --- |
| PC → PLC Inputs | An IO-Link device produces PDI. The AL1590 exposes that port PDI through a configured PLC Input module and a read-only IoT `pdin` object. | A PC-writable IoT object that feeds arbitrary bytes into a PLC Input area is undocumented in the checked material. |
| PLC Outputs → PC | Controller writes the port PDO. `pdout/getdata` is a documented IoT read. The manual restricts IoT changes to PDO to operation without a fieldbus-controller connection. | Readback of changes actually produced by the PLC during an active AR remains untested. PDO readback alone cannot establish actuator acceptance or freshness. |

Use AL1590 instructions `11620510/00`, cover FW 1.2.x.y, PDF 67 for access rules and PDF 117–118 for the raw process-data example. PDF 111 covers parameter backup, PDF 133 covers Node-RED, and PDF 148 covers acyclic I&M. A user-configurable cyclic mailbox is unestablished in the checked definitions.

Keep the GSDML `V2.43-ifm-AL159x-20250804` package 1.8.0.1 separate from that manual scope and actual runtime FW. AL1590 DAP `DIM_AL1590` has `0x10201590`. `IOLM_MODULE_8P` `0x10500000` uses slot 1. Proxy subslot 1 is separate from X1…X8 at subslots 2…9. `IDS_IO-Link_2I_2O` `0x00000203` has PLC Input 3 B and PLC Output 2 B. Input bytes 0–1 are PDI, byte 2 is PQI and PQI bit 7 is PQ. Output bytes 0–1 are PDO. Obtain absolute addresses and module IDs from the configured PLC project. The documented IoT response contains raw hex and supplies no freshness timestamp.

An isolated future test can use a PC-controlled IO-Link device emulator that provides its own PDI. Select a 2I/2O module on an exact GSDML revision, vary a two-byte sequence and value, and compare PLC PDI, PQI/PQ, AR state, PLC PDO and PC readback byte for byte. Test freshness and timeout with changing data. This tests the emulator path and the PDO observer path. A separate configured PROFINET IO Device to Modbus TCP gateway can provide an application mailbox if the system needs one.

On 2026-12-09 the AL1590 HTTPS identity read failed certificate verification before HTTP. The deployed FW and process data remain unknown. No PLC trial was performed. [IFM product documentation](https://www.ifm.com/gb/en/product/AL1590)
