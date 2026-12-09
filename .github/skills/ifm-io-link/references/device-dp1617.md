# IFM DP1617 addressable RGB strip controller

DP1617 controls addressable digital RGB LED strips. DP1615 is a separately documented RGBW controller, and DV1112 is a compatible LED strip. Use the exact IODD for the reported VendorID 310 and DeviceID. The four IODDs have release date 2026-06-10, version V1.3.60.11 and IO-Link revision 1.1.

| Mode | DeviceID | IODD stem | PDIn device → master | PDOut master → device |
| --- | ---: | --- | ---: | ---: |
| Bargraph | 1919 | `00077F` | 2 B | 4 B |
| Segment | 1920 | `000780` | 2 B | 32 B |
| Running-Light | 1921 | `000781` | 2 B | 2 B |
| Position | 1922 | `000782` | 2 B | 4 B |

Interface PDF page 3 for each IODD gives the lengths and BigEndian representation. The Segment interface PDF describes the 256-bit output record from page 4. Use `inspect_iodd.py` on the matching original ZIP, read the reported device identity, and confirm the configured master and controller module support the selected payload length. These maps were parsed and checked against the vendor tables offline.

The EN datasheet, 26. 8. 2026, PDF 2 lists port type A as the IO-Link requirement. Operating instructions `11734472/02`, 09/2026, PDF 10 and 22 give a maximum 1.8 A load and recommend a B-port master for power availability. Determine port compatibility, current budget and wiring from the exact selected master and strip combination. The manual describes a device restart on mode change at PDF 18.

Sources: [IFM instructions](https://media.ifm.com/dam/01a0ee1c-7985-77e1-9bcd-962c1d97b3a3/Original/11734472_02_GB.pdf?contentdisposition=inline), [EN datasheet](https://media.ifm.com/dam/019e3ff2-802f-7cc1-8583-95ce8e3a1a76/Original/DP1617-00_EN-GB.pdf), [IFM IODDs and interface PDFs](https://www.ifm.com/restservices/gb/en/productdetail/relatedDownloads/DP1617), [DV1112 datasheet](https://media.ifm.com/dam/019de04c-1ff9-76a8-aab1-c4871e52ed85/Original/DV1112-00_EN-GB.pdf).
