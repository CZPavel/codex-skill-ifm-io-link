# Evidence, safety, and troubleshooting

## Evidence hierarchy

1. `official`: exact IODD, operating manual, product page, standard, or vendor repository.
2. `empirical`: captured response tied to a recorded model, firmware, port, and timestamp.
3. `derived`: calculation or profile reproducibly derived from official evidence.
4. `unverified`: working note, incomplete capture, similar model, or claim without exact revision.

State the level next to material conclusions. A successful HTTP call is evidence only for transport and service execution, not for the physical meaning of a value.

## Mandatory identity gate

Record exact article, vendor ID, device ID, device firmware, master and firmware, port, IODD release, PD direction and observed length. Stop if the live identity or length differs from the selected profile.

## Mutation boundary

Treat these as mutations: PDOut, ISDU write, System Command, teach, reset, Data Storage restore, firmware, network settings, fieldbus ownership, alarms/tickets, and moneo configuration.

Before a mutation:

- Obtain approval for the exact operation and target.
- Verify vendor ID, device ID and product ID live.
- Read and save the old value without overwriting an existing backup. For write-only System Command index 2, explicitly record that no readable original exists and back up only declared related parameters.
- Check whether a PLC/fieldbus owns PDOut or parameterization.
- Use an isolated maintenance window and define a rollback.
- Execute the smallest change once, read it back where possible, compare normalized hex, and record the result.

Never suggest disabling certificate validation as a permanent fix. Never log tokens or embed credentials in URLs.

The executable gate and required flags are defined in `write-safety.md`.

## Diagnostic order

1. Network route, correct IoT versus fieldbus connector, timeout and TLS.
2. HTTP status and parseable JSON.
3. IoT Core response `code`, correlation ID, address and diagnostic data.
4. Master, port mode and device state.
5. Live vendor/device/product identity.
6. Raw data syntax and length.
7. IODD field geometry, signedness, scaling, special values and reserved bits.
8. PLC/master byte reordering and ownership.

Do not delete session or configuration files while troubleshooting Codex state. For repository synchronization conflicts, preserve backups and use Down then Up as described in `docs/RUNBOOK.md` of the state-sync repository.
