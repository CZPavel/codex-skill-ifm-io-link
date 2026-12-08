# IFM vision and 3D source routing

Identify the device, firmware, acquisition interface and Vision Assistant or SDK version before selecting a protocol reference.

| Target | Evidence in the IFM corpus | Validation scope |
|---|---|---|
| O2D5xx, O2I4xx/O2I5xx, O2U5xx | `O2X5XX-PROG-MAN-MIRROR`, `IFM-GH-o2x5xx-python`, exact Vision Assistant manuals such as `IFM-VA-2110-O2D5XX-OPS-EN` | Read the matching PCIC framing and trigger/result contract. IO-Link handshakes require the exact IODD for the target. |
| O3D300, O3M and O3X1xx | `IFM-VA-2110-O3D300-PROG-EN`, `IFM-VA-2110-O3M-PROG-EN`, `IFM-VA-2110-O3X1XX-PROG-EN` | Check the model-specific acquisition interface, data representation and application version. O3D300 EtherNet/IP advanced mode has its own source `IFM-VA-2110-O3D300-EIP-ADV-EN`. |
| O3R and ifm3d | `IFM-GH-ifm3d`, `IFM-GH-ifm3d-examples`, `IFM-GH-ifm3d-docs` | Record the VPU, connected camera, stream type and SDK version separately. Search the versioned documentation for buffer IDs and transport limits. |
| OPD | `OPD101-IODD`, `OPD101-IODD-PDF`, `IFM-GH-python-opd100-example` | Use the separate OPD101 and OPD100 frame contracts in [device-opd101.md](device-opd101.md). |

These references cover documentation and static examples. Camera triggering, image association, PLC import, frame timing, reconnection and throughput require tests on the target setup.
