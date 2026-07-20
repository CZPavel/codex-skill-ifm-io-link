# Repository guidance

- The canonical publishable skill is `.github/skills/ifm-io-link`.
- Keep `SKILL.md` concise and put detailed facts in flat files under `references/`.
- Runtime scripts must support Python 3.11+ with standard-library dependencies only.
- Default every industrial operation to offline, read-only or dry-run behavior.
- Never invent or generalize an IODD map, pinout, endpoint, firmware feature or fieldbus layout from a similar product.
- Never commit local manuals, archives, IODD packages, vendor images, credentials, private IP addresses, production identifiers or Codex state.
- Require exact device identity, explicit approval, pre-read backup and rollback before a write path can run.
- Tests must remain offline and must not contact IFM, moneo, PLC or other production systems.
