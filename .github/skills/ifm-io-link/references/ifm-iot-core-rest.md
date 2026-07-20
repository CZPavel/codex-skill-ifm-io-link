# IFM IoT Core REST

## Discovery first

Addresses vary by family and firmware. Read `gettree`, preserve the logical service, typical path and actual uniquely discovered path. A write must not proceed with an unconfirmed hardcoded path.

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
python scripts/ifm_iot_core_client.py --base-url https://master.example --port 1 isdu-read 684
```

PDOut may be owned by an active PLC/fieldbus connection. Do not fight ownership or retry a rejected mutation. See `write-safety.md`.

Primary sources: exact AL1306 IoT Core manual, pinned `ifm/iot-core`, and the source registry.
