# IFM DV2131 verified profile

Identity: vendor ID 310, device ID 1176 (`0x000498`), product DV2131. IODD release 2020-03-25, document V1.1. IO-Link 1.1, COM2, 16-bit PDIn and 16-bit PDOut.

The active process map depends on Operating Mode at ISDU index 684:

- value `0`: On/off mode, `OnOffModeIn` and `OnOffModeOut`.
- value `1`: RGB mode, `RGBModeIn` and `RGBModeOut`.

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

Do not use former derived values 1/2. Read index 684 and pass the exact result, for example `--mode-value V_OperatingMode=0`. Signal and buzzer outputs can affect operators and equipment; use dry-run and the full identity/backup gate.
