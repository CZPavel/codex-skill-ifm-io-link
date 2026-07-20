# moneo REST and MQTT

## moneo Platform REST API

Current public documentation is `https://api-docs.moneo.ifm/`. It requires a Bearer Personal Access Token inheriting the creating user's permissions. Keep the PAT in `MONEO_PAT`.

Read endpoints supported by the bundled client:

- `GET /api/platform/v1/nodes`
- `GET /api/platform/v1/processdata/device/{deviceId}/datasource/{datasourceId}`

Use UTC Unix milliseconds for time filters. Page results explicitly. The documented limit is 100 requests per minute per endpoint and moneo instance; handle 429 with bounded backoff. Never print the PAT.

## Master-to-moneo compatibility

IFM documents moneo compatibility for masters communicating through MQTT/JSON, with minimum firmware families depending on DataLine, CabinetLine, StandardLine and PerformanceLine. Use the IoT port for AL13xx/AL19xx RTM scenarios and verify the current compatibility table before deployment.

## MQTT evidence

The official `ifm/moneo-mqtt` Rust crate parses an eight-token topic:

```text
prefix/client-id/device-type/device-ip/device-port/sensor-port/sensor-type/data-source-name
```

Its payload model contains thing ID, data-source name, device path, process-data unit and timestamped values. Treat this repository as evidence for the interface version it documents, not as a universal broker topic contract. Cross-check the live moneo version and current JSON Integration specification.

Use TLS, scoped broker credentials, stable client IDs, bounded queues, explicit QoS/retained-message policy and timestamps in UTC. Do not put credentials, private addresses or production topic names in examples.

Sources: `https://github.com/ifm/moneo-mqtt`, `https://api-docs.moneo.ifm/`, and `https://www.ifm.com/us/en/shared/industry-4-0-moneo/products/technical-requirements-information`.
