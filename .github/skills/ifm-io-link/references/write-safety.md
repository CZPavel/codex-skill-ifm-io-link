# Guarded IFM IoT Core writes

All mutation commands are dry-run unless `--apply` is present. Static profile, selector, condition, access-right, type, length and hex validation occurs before a dry-run result.

## Every applied mutation requires

- `--profile` and exact `--selector`;
- `--expected-vendor-id`, `--expected-device-id`, `--expected-product`;
- exact `--confirm-product`;
- a new `--backup-file` that will not overwrite an existing file;
- `--confirm-maintenance-window`;
- `--confirm-no-fieldbus-owner`;
- live `gettree` discovery of the actual read/write services;
- live identity equality with both the approval and selected profile.

The client sends a mutation only once. If request-code format is `auto`, it negotiates `"request"` versus numeric `10` using read-only `gettree` before the write.

## Operation-specific rules

- `pdout-write`: requires one output process map, selected by `--process-id` or `--mode-value`; validates the full PDOut length.
- `isdu-write`: permits only profile-declared read/write variables. It rejects read-only, write-only and index 2.
- `system-command`: permits only profile-declared values and requires matching `--confirm-system-command`. Persistent/destructive commands additionally require `--confirm-persistent-or-destructive`.

For normal ISDU and PDOut writes, the client pre-reads, writes, reads back, normalizes hex and compares. A mismatch is a device error and the backup records both states plus a concrete rollback.

System Command index 2 is write-only. The client never invents a pre-read; it backs up only declared related parameters and records that the command itself has no readable original state.

## TLS and authentication

TLS verification is mandatory; use `--ca-file` for a private CA. There is no `--insecure` option. Select `none`, `ifm-json`, `basic` or `bearer`. Credentials are read only from `IFM_IOT_USERNAME`, `IFM_IOT_PASSWORD` and `IFM_IOT_TOKEN` and redacted from diagnostics.
