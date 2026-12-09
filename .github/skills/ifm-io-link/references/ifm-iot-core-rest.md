# IFM IoT Core REST

## Discovery first

Addresses vary by family and firmware. Read `gettree`, preserve the logical service, typical path and actual uniquely discovered path. A write must not proceed with an unconfirmed hardcoded path.

Use global `--port-path /exact/discovered/port/root` for an explicitly discovered
non-default layout. Discovery must never select another port by suffix alone.
`identity` reads the attached sensor; `master-identity` reads master identity;
`api-identity` reads `/getidentity` even when authentication prevents tree access.
Do not treat API application/component versions as master firmware identity.
AL1304 observed `swrevision`/`hwrevision` fields and a root identifier that was not
a service prefix. Batch `datatosend` uses data-resource paths, not `/getdata` service
paths on that tested firmware. See master capability profiles for exact scope.

Typical request:

```json
{"code":"request","cid":4711,"adr":"/iolinkmaster/port[1]/iolinkdevice/pdin/getdata"}
```

Verified implementations also use numeric `"code":10`. `--code-format auto` probes only read-only `gettree`; it never retries a write in another format.

Typical services include `gettree`, `/querytree`, `/getdatamulti`, PDIn/PDOut get/set and `iolreadacyclic`/`iolwriteacyclic`. Check HTTP status, parseable JSON, IoT Core `code`, expected data shape, value presence, hex and length.

## Authentication and TLS

- `none`: no authentication.
- `ifm-json`: Base64 UTF-8 `auth.user` and `auth.passwd` in the request body as documented for applicable AL13/AL19 firmware.
- `basic`: HTTP Basic header.
- `bearer`: Bearer token header.

Credentials come only from `IFM_IOT_USERNAME`, `IFM_IOT_PASSWORD` and `IFM_IOT_TOKEN`. Authenticated operation requires HTTPS. Standard CA validation is always active; use `--ca-file` for a plant CA. There is no insecure mode.

## Read examples

```powershell
python scripts/ifm_iot_core_client.py --base-url https://master.example --ca-file plant-ca.pem --port 1 discover
python scripts/ifm_iot_core_client.py --base-url https://master.example --port 1 identity
python scripts/ifm_iot_core_client.py --base-url https://master.example api-identity
python scripts/ifm_iot_core_client.py --base-url https://master.example --port 1 master-identity
python scripts/ifm_iot_core_client.py --base-url https://master.example --port 1 isdu-read 684
```

PDOut may be owned by an active PLC/fieldbus connection. Do not fight ownership or retry a rejected mutation. See `write-safety.md`.

Raw `get`/`call` reject mutations and unknown services through the same classifier.
HTTP200 alone is insufficient: preserve IoT service code, validity/PQI and raw bytes.

Primary sources: exact AL1306 IoT Core manual, pinned `ifm/iot-core`, and the source registry.
