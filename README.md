# Codex Skill: IFM IO-Link

Public Codex skill for evidence-driven work with IFM and generic IO-Link equipment. The primary path is IFM IoT Core REST/JSON and IODD-based decoding; moneo REST/MQTT is supported directly, while OPC UA and industrial fieldbuses are covered as integration choices.

## Capabilities

- Inspect IODD 1.1 XML or ZIP packages and generate machine-readable device profiles.
- Decode signed, unsigned, Boolean and scaled PDIn/PDOut fields using IODD bit offsets.
- Read IFM IoT Core identity, tree, process data and ISDU with bounded timeouts.
- Gate PDOut and ISDU mutations behind dry-run, identity, confirmation and backup checks.
- Query moneo topology and historical process data using a PAT from `MONEO_PAT`.
- Use verified profiles for AL1304, AL1306, O1D110, OPD101 and DV2131.

The canonical skill is `.github/skills/ifm-io-link`. Raw IFM manuals, IODD archives, images and working notes are intentionally excluded from the public repository.

## Instalace / Installation

```powershell
$Installer = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-installer\scripts\install-skill-from-github.py"
python $Installer --repo CZPavel/codex-skill-ifm-io-link --ref v1.0.0 --path .github/skills/ifm-io-link --name ifm-io-link
```

The installer requires that the destination does not already exist. Preserve any existing installation as a backup instead of deleting it as a first step.

## Validace / Validation

```powershell
$Validator = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-creator\scripts\quick_validate.py"
python $Validator .github/skills/ifm-io-link
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Runtime scripts use only the Python 3.11+ standard library. Automated tests are offline and never contact or mutate industrial equipment.

## Safety and licensing

All writes are dry-run by default. Production writes require explicit approval, exact identity, a pre-read backup and rollback.

Project code and original text are MIT licensed. IFM, IO-Link Community and other source documents retain their own terms and are referenced rather than redistributed.
