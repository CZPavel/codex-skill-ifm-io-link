# Codex Skill: IFM IO-Link

Public bilingual Codex skill for evidence-driven IFM and generic IO-Link work. The core covers IODD model resolution, process-data decoding, IFM IoT Core REST and guarded writes. moneo REST is implemented; MQTT, OPC UA and industrial fieldbuses remain integration references rather than bundled protocol clients.

## Capabilities

- Resolve IODD 1.1 XML/ZIP packages, multiple variants, localization, datatype/record references, conditional maps and engineering metadata.
- Decode Integer, UInteger, Boolean, Float, String and OctetString fields with strict length, signedness, special-value and evidence handling.
- Decode sensor profiles O1D110, OPD101 and DV2131. AL1304/AL1590 have separate evidence-scoped master capability profiles; they are not sensor IODDs.
- Read IFM IoT Core identity, live tree, process data and ISDU with TLS verification, bounded timeouts and environment-only authentication.
- Gate PDOut, ISDU and declared System Commands behind static profile validation, live discovery, exact identity, confirmations, exclusive backup and readback.
- Query moneo topology and historical data with a PAT from `MONEO_PAT`.

The canonical skill is `.github/skills/ifm-io-link`. Raw manuals, IODD packages, images, macros and working notes are intentionally excluded from publication. See [master capability guide](.github/skills/ifm-io-link/references/master-capabilities.md) and [verified KB lookup](.github/skills/ifm-io-link/references/knowledge-lookup.md). Documentation, simulations and read-only hardware captures have separate verification states; a capability profile does not authorize a write.

## Instalace / Installation

```powershell
$Installer = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-installer\scripts\install-skill-from-github.py"
python $Installer --repo CZPavel/codex-skill-ifm-io-link --ref v1.1.0 --path .github/skills/ifm-io-link --name ifm-io-link
```

The installer refuses an existing destination. Move the old installation to a verified backup path; do not delete it as the first step.

## Validace / Validation

```powershell
$Validator = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-creator\scripts\quick_validate.py"
python $Validator .github/skills/ifm-io-link
python -m pip install -r requirements-dev.txt
python -m compileall -q .github/skills/ifm-io-link/scripts
python -m pytest -q
```

Runtime scripts require Python 3.11+ and use only the standard library. `pytest` and `jsonschema` are development-only dependencies. Automated tests are offline and never contact industrial equipment.

## Safety and licensing

Writes are dry-run by default. Applied writes require the exact profile and identity, a maintenance window, confirmation that no fieldbus owns the output, a new backup file and post-write verification. System Commands use a dedicated allowlist and never fake a pre-read of write-only index 2.

Project code and original text are MIT licensed. IFM, IO-Link Community and other source documents retain their own terms and are referenced rather than redistributed.
