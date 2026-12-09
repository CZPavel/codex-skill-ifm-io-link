# Codex Skill: IFM IO-Link and Vision

Public bilingual Codex skill for IFM IO-Link and O2D542 integration. The shared Python connector supports a unified CLI, MCP stdio and real-protocol loopback simulations. Existing IODD, IoT Core, moneo REST and knowledge lookup entry points remain available.

## Capabilities

- Resolve IODD 1.1 XML/ZIP packages, multiple variants, localization, datatype/record references, conditional maps and engineering metadata.
- Decode Integer, UInteger, Boolean, Float, String and OctetString fields with strict length, signedness, special-value and evidence handling.
- Decode sensor profiles O1D110, OPD101 and DV2131. AL1304/AL1590 have separate evidence-scoped master capability profiles; they are not sensor IODDs.
- Read IFM IoT Core identity, live tree, process data and ISDU with TLS verification, bounded timeouts and environment-only authentication.
- Gate PDOut, ISDU and declared System Commands behind static profile validation, live discovery, exact identity, confirmations, exclusive backup and readback.
- Query moneo topology and historical data with a PAT from `MONEO_PAT`.
- Use `ifmctl` or MCP for named targets, diagnostics, scoped mutations and bounded monitoring. Exercise an AL1304/O1D110 subset and an O2D542 subset over local HTTP, XML-RPC and PCIC transports.
- Use O2D542 XML-RPC and PCIC for discovery, native backups, program management, camera-side AF/AE and fresh trigger results with correlated images. The [headless O2D542 runbook](.github/skills/ifm-io-link/references/o2d542-headless-service.md) covers guarded static IP, PROFINET disable, firmware service, reset and temporary IP recovery.
- Use the [AL1590 CLI/API workflow](.github/skills/ifm-io-link/references/al1590-automation.md) for verified IoT Core HTTPS, identity, diagnostics and scoped Application Tag backup, write and restore. The same connector includes a revision-aware Node-RED Admin workflow for a fixed synthetic flow. The [AL1590 evidence and PLC matrix](.github/skills/ifm-io-link/references/master-al1590-profinet.md) records which parts ran on hardware.

The canonical skill is `.github/skills/ifm-io-link`. Raw manuals, IODD packages, images, macros and working notes are intentionally excluded from publication. See [master capability guide](.github/skills/ifm-io-link/references/master-capabilities.md) and [verified KB lookup](.github/skills/ifm-io-link/references/knowledge-lookup.md). Documentation, simulations and read-only hardware captures have separate verification states; a capability profile does not authorize a write.

## Instalace / Installation

```powershell
$Installer = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-installer\scripts\install-skill-from-github.py"
python -X utf8 $Installer --repo CZPavel/codex-skill-ifm-io-link --ref v1.4.1 --path .github/skills/ifm-io-link --name ifm-io-link
```

The installer refuses an existing destination. Move the old installation to a verified backup path; do not delete it as the first step.

The skill includes `scripts/ifmctl.py`. For installed command entry points use `python -m pip install .` in a venv from this checkout. See the [connector and MCP guide](.github/skills/ifm-io-link/references/shared-connector.md), [O2D542 runbook](.github/skills/ifm-io-link/references/o2d542-connector.md) and [Node-RED flow](examples/node-red/o2d542-trigger.json).

## Validace / Validation

```powershell
$Validator = Join-Path $env:USERPROFILE ".codex\skills\.system\skill-creator\scripts\quick_validate.py"
python -X utf8 $Validator .github/skills/ifm-io-link
python -m pip install -r requirements-dev.txt
python -m compileall -q .github/skills/ifm-io-link/scripts
python -m pytest -q
```

Runtime scripts use only the standard library. Development dependencies also include the official MCP client used by the stdio integration test. Automated tests never contact industrial equipment.

## Safety and licensing

Writes are dry-run by default. Applied writes require the exact profile and identity, a maintenance window, confirmation that no fieldbus owns the output, a new backup file and post-write verification. System Commands use a dedicated allowlist and never fake a pre-read of write-only index 2.

Project code and original text are MIT licensed. IFM, IO-Link Community and other source documents retain their own terms and are referenced rather than redistributed.
