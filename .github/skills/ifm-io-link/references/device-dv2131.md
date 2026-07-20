# IFM DV2131 verified profile

Identity: vendor ID 310, device ID 1176 (`0x000498`), product DV2131. IODD release 2020-03-25, document V1.1. IO-Link 1.1, COM2, 16-bit PDIn and 16-bit PDOut.

The active process map depends on Operating Mode at ISDU index 684:

- On/off mode: `OnOffModeIn` and `OnOffModeOut`.
- RGB mode: `RGBModeIn` and `RGBModeOut`.

Both PDIn variants expose feedback button at bit 8 and Status8..Status1 at bits 7..0.

On/off PDOut:

- Buzzer style bits 14..12.
- Buzzer bit 8.
- LED-c, LED-b and LED-a at bits 2, 1 and 0.

RGB PDOut:

- Buzzer style bits 14..12.
- Buzzer bit 8.
- Segment appearance bits 6..4.
- Segment color bits 3..0.

Do not decode or write the 16-bit word without reading Operating Mode. Signal and buzzer outputs can affect operators and equipment; use dry-run and the full identity/backup gate.
