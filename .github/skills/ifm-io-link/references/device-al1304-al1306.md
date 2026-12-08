# IFM AL1304 and AL1306

These are master integration references only. The bundled `device-profiles.json` contains no AL1304/AL1306 machine profile and must not be used as one.

## Shared DataLine pattern

Both are PROFINET masters with IO-Link 1.1 and a separate IoT path, enabling PLC and IT access. Verify firmware, power topology, connector assignment, current budget, protection rating and supported security services on the exact article.

## AL1306

- Eight Class A IO-Link ports; COM1/COM2/COM3.
- PROFINET fieldbus and separate IoT Ethernet interface.
- Supply 20–30 V DC; total sensor supply up to 3.6 A under documented conditions.
- Product data lists IP65/IP66/IP67.
- Local operating instructions `11501191_02_GB.pdf`, edition 07/2024, contain the firmware-specific IoT Core programmer notes.
- Local GSDML Integration Edition 2 is `GSDML-V2.35-ifm-AL1x0x-20241112-144500.xml` inside the excluded archive.

## AL1304

- Four Class A IO-Link ports; COM1/COM2/COM3.
- PROFINET plus separate IoT interface.
- Baseline data: 20–30 V DC and total sensor supply up to 3.6 A.
- The local source inventory now includes exact AL1304 manual `11501189/02; 07/2024` (97 pages). See `master-al1304.json` for source hash, mapping locator and bounded read-only runtime observations; this is not an IODD sensor profile.

## Network separation

Do not confuse the PROFINET connectors with the IoT connector. Keep IT polling independent from deterministic PLC traffic. Before PDOut writes, determine which interface owns the process output and whether the PLC is connected.

Never treat a lab link-local/default address or a previously observed project address as a universal factory setting.
