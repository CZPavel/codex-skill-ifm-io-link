# IFM O1D110 verified profile

Identity: vendor ID 310, device ID 1547 (`0x00060B`), product O1D110. IODD release 2024-11-19, document V1.3.14.4. IO-Link 1.1, COM2, 64-bit PDIn and no IODD-defined PDOut.

## PDIn

| Field | bitOffset | Bits | Type | Engineering value |
|---|---:|---:|---|---|
| Distance | 48 | 16 | signed | raw mm |
| Reflectivity | 16 | 16 | signed | raw % |
| Device status | 4 | 4 | unsigned enum | 0 OK, 1 maintenance, 2 out of spec, 3 check, 4 failure |
| OUT2 | 1 | 1 | Boolean | switching state |
| OUT1 | 0 | 1 | Boolean | switching state |

For distance and reflectivity: `-32760` is underload, `32760` overload and `32764` NoData. Recognize these before scaling.

Golden vector:

```text
0320000000390001
distance=800 mm, reflectivity=57 %, status=0, OUT2=false, OUT1=true
```

Important ISDU variables include OU1 index 580 and OU2 index 590. Values are binary UInteger8 bytes: logical value 5 is hex `05`, not ASCII `35`.

System Command index 2 is write-only. Factory reset and teach commands are mutations and require the full safety gate.
