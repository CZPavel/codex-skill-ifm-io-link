# Shared IFM connector

The Python 3.11+ standard-library runtime serves `ifmctl`, `ifm-mcp` (stdio),
`ifm-simulator`, and `ifm_connector.service.ConnectorService`. The installed
skill provides `scripts/ifmctl.py`, which can also run without a wheel.

## Simulator

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
$Ifm = (Resolve-Path .\.venv\Scripts\ifmctl.exe).Path
$IfmConfig = Join-Path $env:TEMP ('ifm-sim-' + [guid]::NewGuid().ToString('N') + '.json')
& $Ifm simulator --config-out $IfmConfig --duration 300
```

In another window use the same executable and config path:

```powershell
& $Ifm --config $IfmConfig --target sim-master --json pdin
& $Ifm --config $IfmConfig --target sim-camera --json trigger --image --apply
& $Ifm --config $IfmConfig --target sim-camera --json monitor --count 5 --interval 1 --duration 20 --apply
```

The lab simulator binds loopback and generates both targets. The master models
the exercised AL1304 service subset and O1D110 eight-byte PDIn. The vision
profile runs XML-RPC and PCIC with synthetic mono8 pixels. Use
`ifmctl simulator --help` for faults. Callers receive raw and decoded values
with their source. Optical inspection, physical I/O, firmware, and PROFINET
need separate evidence.

## Named targets and writes

`--config` overrides `%APPDATA%/ifm-connector/config.json`. Set `IFM_CONFIG`
to share a selected config with Node-RED. Resolve the real host and verify
its identity before allocating a local backup directory.

```json
{
  "targets": {
    "camera": {
      "backend": "o2d",
      "host": "camera.example.test",
      "rpc_port": 80,
      "pcic_port": 50010,
      "timeout": 8,
      "backup_dir": "./camera-backups",
      "permissions": { "write": false }
    }
  }
}
```

For an authorized camera set `write` to true, `model` to `O2D542` and
`mac` or `serial` to an exact verified value. Limit `operations` to the
planned mutations. `--apply` executes a mutation. Persistent camera changes
create a native pre-change export. After a timeout, inspect device state
before deciding whether to repeat. IO-Link writes require a configured
master model and serial plus the existing per-operation identity,
maintenance, fieldbus ownership, backup and readback controls. Conditional
PDOut restore is disabled until a backup binds the process mode and map.

```powershell
ifmctl network-discover --interface $LabIpv4 --timeout 3
ifmctl --config $IfmConfig --target camera --json identity
ifmctl --config $IfmConfig --target camera --json doctor --interface $LabIpv4
ifmctl --config $IfmConfig --target camera --json applications
ifmctl --config $IfmConfig --target camera --json backup --path $NewCameraBackup
ifmctl --config $IfmConfig --target camera --json application-import --path $VerifiedApplication
ifmctl --config $IfmConfig --target camera --json application-import --path $VerifiedApplication --apply
```

Full camera `restore` accepts native configuration archives. Flags
`1`, `16`, and `17` select global settings, applications, or both.
This overwrites the selected sections. Check the effect with a fresh export
and trigger after an import. An application copy or import has a new ID.
Use the actual returned index and the updated list.

An uncertain camera change reports `outcome: "unknown"`, `retry_safe: false`,
the target identity, phase, backup path and session cleanup. Read back the
device before choosing any further action. A camera with an empty inventory
can answer identity and diagnostics while having no application to run.

## Codex MCP

```powershell
$SkillRoot = Join-Path $env:USERPROFILE '.codex\skills\ifm-io-link'
$Python = (Get-Command python.exe).Source
codex mcp add ifm -- $Python (Join-Path $SkillRoot 'scripts\ifmctl.py') --config $IfmConfig mcp
codex mcp get ifm
```

Use the listed tools such as `ifm_identity`, `ifm_doctor`, `ifm_applications`, `ifm_pdin`
and `ifm_trigger`. MCP uses UTF-8 newline-delimited JSON-RPC on stdout and
the same authorization as the CLI. Keep `apply` false for previews.
MCP file arguments are restricted to `mcp.read_roots` and `mcp.write_roots`
in the trusted config, the target `backup_dir`, or permitted profile paths.
Relative MCP file arguments resolve inside the first allowed directory.
Relative target data paths resolve against the config file.

For `ifm_trigger` and `ifm_monitor`, set `image=true` to request evidence
as native MCP image content. A supported frame requires a fresh completed
result with `image_correlated: true`. The text and structured metadata omit
pixel bytes. Valid OK/NOK results with missing evidence carry a warning
and issue no additional trigger. CLI JSON retains the image payload for
clients including Node-RED.
`ifm_image` reads the last available frame as a snapshot and reports no
inspection correlation.

## Node-RED

Import `examples/node-red/o2d542-trigger.json` into a separate flow. Start
Node-RED with the venv Scripts directory on PATH and `IFM_CONFIG` pointing
to a target named `camera`. For the generated simulator config, use
`sim-camera` in the Exec node instead. The fixed command receives no
message-derived shell arguments. Manual Inject starts one inspection.
The flow routes inspection JSON, correlated image Buffer plus metadata,
and diagnostic messages to separate outputs. `valid` marks fresh data and
`ok` carries the inspection judgment. Fresh OK and NOK results still flow
when the image goes missing. The image output requires strict
`image_correlated === true`. Missing or uncorrelated images produce a warning.
Each explicit Inject launches at most one trigger.
