# AL1590 automation through IoT Core and Node-RED

The lab device was AL1590 AB, firmware `1.7.0.2`, tested on 2026-12-09.
The device was then updated to `1.8.0.1` and tested again.
See [firmware update](al1590-firmware.md),
[monitoring](master-al1590-monitoring.md) and
[hardware evidence and fieldbus boundaries](master-al1590-profinet.md).

## Named AL1590 target and login

Use the DNS name in the enrolled certificate SAN as the HTTPS host. Keep
network and secret settings in a private target profile. For ordinary routed
HTTPS with a trusted issuer, omit the explicit leaf pin and Windows routing
fields. For a direct-link Windows setup use the independently checked peer
address, the PC's Ethernet source IPv4 and its interface index. The connector
keeps TLS hostname and validity checks active. It checks the optional enrolled
leaf SHA-256 on every connection and refuses redirects.

```json
{
  "targets": {
    "al1590-lab": {
      "backend": "iot",
      "base_url": "https://al1590-host.example/api",
      "code_format": "string",
      "auth_mode": "ifm-json",
      "auth_env": {"username": "AL1590_USERNAME", "password": "AL1590_PASSWORD"},
      "ca_file": "trust/enrolled-device.pem",
      "backup_dir": "private/al1590",
      "permissions": {"write": false, "model": "AL1590"}
    }
  }
}
```

In the fallback setup with a non-self-signed leaf and unavailable trust chain,
use the single enrolled leaf PEM as `ca_file` together with `tls_leaf_sha256`.
Set `connect_address`, `source_ip`, and `interface_index` only for the target
that needs explicit routing. Verify device identity and the certificate through
separate evidence before enrolling it. Keep the enrollment off the public repo.

`doctor` reads public `GET /getidentity` at the HTTPS origin. A temporary
`auth_mode: "none"` profile can read it before credential setup. In the
`must_change` state, follow the vendor's new Webserver first-setup guide. The
headless procedure verified on `1.7.0.2` used `POST /api`, `adr: "/gettree"`
and `auth: {"user":"<base64>", "passwd":"<base64>"}`. The tree exposed
`securityconfig_base` with its exact `password/setdata` service. One POST to
that address with the initial auth and `data: {"value":"<base64 new password>"}`
returned HTTP 200 / IoT 200. Verify public state `required` and an authenticated
tree read with the new secret. Store the new credential privately before
sending the request. Base64 is the JSON encoding and requires verified TLS.
Use documented initial credentials only on a verified target in `must_change`.

The installed `ifm-al1590-onboard` entry point (or
`scripts/al1590_onboard.py`) automates this exchange. Its named target needs
the independently enrolled leaf and expected `permissions.model`,
`permissions.serial`, `permissions.mac`, and `permissions.firmware`.
Start with `ifm-al1590-onboard --config targets.json --target al1590-lab`.
For an approved first login use `--apply --confirm-enrollment
--new-password-env AL1590_NEW_PASSWORD`. Set the initial and replacement
credentials at process scope and store the replacement securely before use.
The lab API exchange predates this reusable wrapper. The wrapper's successful
and lost-response branches are covered by offline tests.

[IFM First Setup Guide, new webserver](https://www.ifm.com/de/en/download/eco310_StartupPackage_AL159x)
and [ifm IoT Core API and SDK](https://github.com/ifm/iot-core).

## CLI and Python

```powershell
ifmctl --config targets.json --target al1590-lab doctor
ifmctl --config targets.json --target al1590-lab master-identity
ifmctl --config targets.json --target al1590-lab diagnostics
ifmctl --config targets.json --target al1590-lab master-config-read
ifmctl --config targets.json --target al1590-lab master-config-export --backup-file private/al1590/baseline.json
# Dry-run uses the live baseline and sends no mutation.
ifmctl --config targets.json --target al1590-lab master-config-set --value Bench --backup-file private/al1590/tag-before.json
# Apply only with target permissions and exact model, serial and MAC pins.
ifmctl --config targets.json --target al1590-lab master-config-set --value Bench --backup-file private/al1590/tag-before.json --apply --confirm-maintenance-window
ifmctl --config targets.json --target al1590-lab master-config-restore --backup-file private/al1590/tag-before.json --apply --confirm-maintenance-window
```

Use exact `permissions.operations` for `master-config-set` and
`master-config-restore` plus `permissions.write`, `model`, `serial` and `mac`.
The observed write allowlist covers Application Tag on firmware `1.7.0.2`.
Keep one operator during the change. A new backup retains the original
value, which can be JSON `null`. Restore checks the backup identity and
refuses an intervening third value. An uncertain reply prompts readback
without replay. Review the recorded baseline and live value before retrying.
The export is a scoped evidence snapshot. It cannot restore a whole master.

```python
from ifm_connector.service import ConnectorService, load_config

service = ConnectorService(load_config("targets.json"))
result = service.execute("master-config-read", "al1590-lab")
print(result["data"]["configuration"]["application_tag"])
```

For stdio use `ifmctl --config targets.json mcp` and tool names
`ifm_doctor`, `ifm_diagnostics` and `ifm_master_config_read` (and the
other `ifm_master_config_*` equivalents). Restrict MCP file paths to explicit
private read/write roots and target backup scope. Keep credentials at process
scope and send named tool targets only.

## Embedded Node-RED workflow

The direct-XI1 tests used AL1590 AB firmware `1.7.0.2` / Node-RED
`4.1.4-22` and firmware `1.8.0.1` / Node-RED `5.0.9`. On both versions
the same hostname and pinned leaf worked on ports 443 and 1880.
Start and stop are IoT Core service calls. Admin and application HTTP
routes use HTTPS on TCP 1880.

1. Use `master-config-read` to capture identity, firmware, status and
   version. Before starting a stopped runtime, review stored-flow startup
   effects or isolate the unit. This trial had one direct PC–XI1 connection,
   with fieldbus and all X1–X8 devices disconnected.
2. Discover the exact `application/node-red/status/start` and `stop`
   addresses in the authenticated tree. Send one IoT Core request to the
   full `start` address, with the normal auth envelope and no `data` field.
   The test received HTTP 200 / IoT 200. Poll authenticated
   `application/node-red/status/getdata` with a deadline until it reports
   `running`. The Admin port can become ready after the IoT status changes.
3. Use the certificate SAN hostname and the enrolled trust on
   `https://<master-host>:1880`. Check `GET /auth/login` for
   `type: credentials`. On this unit the AL1590 administrator credentials
   were accepted by the Node-RED login. POST a form to `/auth/token` over
   that verified TLS connection with `client_id=node-red-admin`,
   `grant_type=password`, a `scope` of `read` for inspection or `*` for
   the approved deploy and rollback, and the `username` and `password`
   fields. Pass the returned Bearer token through the Node-RED token
   environment reference. Keep credentials and tokens out of commands
   recorded in shell history and out of backups. Unauthenticated Admin
   reads returned 401.

Configure a private `backup_dir` and a `node_red` section such as:

```json
{
  "admin_url": "https://al1590-host.example:1880",
  "token_env": "AL1590_NODE_RED_TOKEN",
  "runtime_state": "running",
  "backup_restore_reviewed": true
}
```

Match the hostname in the IoT Core target URL so the connector can reuse
its explicit route and pinned HTTPS transport. Set the runtime and backup
assertions after observing the state and checking backup coverage. This
unit used the Admin API at the root path. The earlier FW 1.2.x.y manual's
plain HTTP example has a different firmware scope.

```powershell
ifmctl --target al1590-lab node-red-inspect
ifmctl --target al1590-lab node-red-export --path export.json
ifmctl --target al1590-lab node-red-validate --run-id bench
ifmctl --target al1590-lab node-red-plan --run-id bench --path plan.json
ifmctl --target al1590-lab node-red-deploy --plan-file plan.json --receipt-file receipt.json
ifmctl --target al1590-lab node-red-deploy --plan-file plan.json --receipt-file receipt.json --apply --confirm-runtime-reviewed
ifmctl --target al1590-lab node-red-verify --receipt-file receipt.json
# GET the synthetic application endpoint before rollback.
ifmctl --target al1590-lab node-red-rollback --receipt-file receipt.json --path rollback.json --apply --confirm-runtime-reviewed
```

The same operations are exposed as MCP tools, for example
`ifm_node_red_plan`. Create the flow from Python with
`ifm_connector.node_red.generate_synthetic_flow("bench")`. It performs one
bounded application GET at `/ifm-lab/bench/synthetic` with deterministic
output `value: 42` and `quality: "synthetic"`. Confirm the application
base path from `GET /settings` (`httpNodeRoot` was `/` here). The physical
AL1590 returned HTTP 200 with the expected synthetic result on both firmware
versions. After rollback,
`GET /flows` matched both the original empty flow list and its revision,
and the application endpoint returned HTTP 404.

Revoke the Bearer token by sending a JSON object with the `token` property
to `POST /auth/revoke` using that same token in the Authorization header.
The test returned 200 and a subsequent authenticated Admin read with the
revoked token returned 401. If the original state was `stopped`, call the
discovered IoT Core `stop` service once, then verify `stopped` and check
that TCP 1880 no longer accepts a connection.

On `1.8.0.1` the authorized session also read `/flows/state` and
`/diagnostics` over HTTPS. Both returned HTTP 200. The latter exposed
Node.js memory and device OS/runtime metrics. The
[monitoring reference](master-al1590-monitoring.md) lists the read-back scope.

The Admin client uses v2 `rev`, the complete merged configuration and
`Node-RED-Deployment-Type: nodes`. On conflict it refreshes without retry.
Review foreign flow, config nodes, credentials and persistent context before
apply. The private export and recovery artifacts describe the flow
configuration. Use a manufacturer-supported procedure to protect runtime
credentials and context. Verify rollback of owned nodes and preserve changes
made to other flows after the initial export.

The hardware trial used an empty flow baseline and establishes restoration of
that configuration. Nonempty flows, restoration of credentials or persistent
context, and power-cycle persistence remain outside the hardware evidence.

[Node-RED Admin authentication](https://nodered.org/docs/api/admin/oauth) ·
[Node-RED Admin API v2](https://nodered.org/docs/api/admin/methods/post/flows/) ·
[IFM/CERT@VDE advisory](https://certvde.com/de/advisories/VDE-2026-158/).
