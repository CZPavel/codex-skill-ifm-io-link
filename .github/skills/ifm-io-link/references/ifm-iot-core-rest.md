# IFM IoT Core REST

## Discovery first

IFM masters expose a tree of structures, data, services and events. Addresses and security behavior vary by family and firmware. Start with `getidentity` and `gettree`; never assume that a path from another master exists.

Typical POST request:

```json
{
  "code": "request",
  "cid": 4711,
  "adr": "/iolinkmaster/port[1]/iolinkdevice/pdin/getdata"
}
```

Typical success includes `code: 200` and `data.value`. Some firmware also supports direct GET. Use the exact endpoint required by the master, such as the root or `/addbatch`.

## Common services

| Purpose | Address or pattern |
|---|---|
| Tree | `gettree` |
| Query | `/querytree` |
| Multi-read | `/getdatamulti`, data `{"datatosend": [...]}` |
| PDIn | `/iolinkmaster/port[n]/iolinkdevice/pdin/getdata` |
| PDOut | `/iolinkmaster/port[n]/iolinkdevice/pdout/setdata` |
| ISDU read | `/iolinkmaster/port[n]/iolinkdevice/iolreadacyclic` |
| ISDU write | `/iolinkmaster/port[n]/iolinkdevice/iolwriteacyclic` |

ISDU read data:

```json
{"index": 21, "subindex": 0}
```

PDOut write data:

```json
{"newvalue": "18"}
```

ISDU write data:

```json
{"index": 684, "subindex": 0, "value": "01"}
```

## Response handling

Separate HTTP errors from IoT Core `code`. Check expected data shape, hex syntax and length. Codes 4xx/5xx are protocol/service errors; the open-source IoT Core also reserves application errors in the 900 range. Treat missing identity fields or ambiguous `getdatamulti` shapes as failure.

PDOut may be owned by an active PLC/fieldbus connection. Do not fight ownership or repeatedly retry a rejected write.

Sources: `https://github.com/ifm/iot-core`, local AL13/AL19 startup packages, and exact master operating instructions listed in `source-registry.json`.
