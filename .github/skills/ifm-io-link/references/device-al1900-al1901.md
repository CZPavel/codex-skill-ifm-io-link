# CabinetLine AL1900 and AL1901

Both devices are DIN-rail IP20 PROFINET CabinetLine masters with eight Class A IO-Link ports and COMBICON wiring. AL1304 and AL1306 are DataLine units with respectively four and eight Class A ports and M12 connector drawings. Use the exact electrical drawing, supply limits, port class and GSDML for the target.

| Model | Operating instructions | GSDML scope | Commissioning evidence |
| --- | --- | --- | --- |
| AL1900 | `80284837/03`, 10/2021, EN, FW 3.1.x | `GSDML-V2.34-ifm-AL1900-20181105.xml` from IFM package 3.1.99, DAP `DIM 1`, module ident `0x10100000` | DIN connections PDF 15–19. Configure `8 Ports` in slot 1 as shown in PDF 77. Port layout PDF 79, cyclic data PDF 80, PQI PDF 96. |
| AL1901 | `11573500/01`, 07/2024, EN-GB | `GSDML-V2.35-ifm-AL1x0x-20241112-144500.xml`, DAP `DIM_AL1901`, ident `0x10201901` | Electrical connection §6, IoT Core §9.2, and PROFINET §9.4 from PDF 62. Datasheet PDF 2 documents Integration Edition 2, S2 and CiR. |

On the AL1900 drawing PDF 19, the PWR and system LED strip is vertical to the right of the Ethernet connectors. Callout 2 identifies the PWR, RDY/BF/SF and IoT status group. Callout 3 identifies the IoT X23 LNK indication. Callout 4 identifies LNK/ACT on PROFINET ports X21 and X22. The repeated group 1 identifies IOL/DI indicators. Use the LED state legend on PDF 20–21. This is an offline observation from figure `FIG-DEVICE-MANUAL-3154B5BF6EFE-P0019-F02`.

For AL1900 FW 3.1.x, the PQI table at PDF 96 gives bits 7 through 0 as `PQ, DE, DA, reserved, reserved, reserved, DI2, DI4`. Use the separate DataLine and AL1590 mappings for those models. Verify project addresses and deployed FW before diagnosing a live PLC.

Sources: [AL1900 document listing](https://www.ifm.com/restservices/gb/en/productdetail/documents/AL1900), [AL1900 datasheet](https://media.ifm.com/dam/38fdf49d-184a-47c3-a130-662ccf18131c/Original/AL1900-00_EN-GB.pdf), [AL1901 instructions](https://media.ifm.com/dam/01a0a4cd-68ca-770e-878a-cbd28b9b1ee5/Original/11573500_01_GB.pdf?contentdisposition=inline), [AL1901 datasheet](https://media.ifm.com/dam/7ba27bde-af14-4b9c-b27e-f9e4a829eea0/Original/AL1901-00_EN-GB.pdf).
