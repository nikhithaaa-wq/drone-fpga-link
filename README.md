# Low-Latency Thermal + Visible Fusion Downlink (FPGA + Raspberry Pi 5)

Goal: lowest glass-to-glass latency and highest frame rate from drone cameras to the
Ground Control Station (GCS), robust to multipath/reflections and extreme climates.

## 1. Block diagram

```mermaid
flowchart LR
  subgraph AIR["Airborne unit (sealed, conduction-cooled enclosure)"]
    VIS["Visible camera\nMIPI CSI-2 1080p60 / 4K30"] --> MIPI
    THM["Thermal core\nFLIR Boson 640 @60Hz\n(CMOS/USB/MIPI)"] --> TIF
    subgraph FPGA["AMD Kria K26 SOM (industrial, -40..+100C Tj)"]
      MIPI["MIPI CSI-2 Rx + ISP"] --> FUS
      TIF["Thermal Rx + AGC"] --> SC["VPSS scaler\n640x512 -> 1920x1080"] --> FUS
      FUS["fusion_top (HLS)\nalign + colormap + alpha blend\nline-streaming, <1 ms"] --> CSC["VPSS RGB->NV12"]
      CSC --> VCU["VCU H.264/H.265\nlow-latency, 8 slices,\nGDR, no B-frames"]
      VCU --> PKT["RTP + FEC packetiser\n(WFB-ng on A53 cores)"]
    end
    PKT --> RADIO["Radio: WFB-ng (802.11 inj.)\nor Doodle Labs / Microhard MIMO\n2x2, antenna diversity"]
    RPI["Raspberry Pi 5 / CM5\nMAVLink router, AI analytics,\nlink-adaptation controller"] <-->|"GbE / PCIe"| FPGA
    FC["Flight controller\n(PX4/ArduPilot)"] <-->|UART MAVLink| RPI
  end
  RADIO -. "RF link (FEC, no ARQ)" .-> GRX
  subgraph GCS["Ground Control Station"]
    GRX["Diversity Rx\n(2+ antennas)"] --> DEC["HW decoder\nNVDEC / VA-API\njitterbuffer 0-20 ms"] --> DISP["QGroundControl / display"]
  end
```

Key principle: **video never touches the Pi 5** (the Pi 5 has no H.264/H.265 hardware
encoder). The Pi handles control, telemetry, analytics and adaptive bitrate decisions.

## 2. Latency budget (1080p60, target)

| Stage | Pi-5-only (sw x264) | FPGA path |
|---|---|---|
| Sensor exposure + readout | 16.7 ms | 16.7 ms |
| ISP / fusion | 17–33 ms (frame-buffered) | ~0.5 ms (line-streamed) |
| Encode | 60–150 ms | 4–8 ms (slice output, 8 slices) |
| Packetise + FEC | 2–5 ms | 1–3 ms |
| Air link (incl. multipath) | 50–300 ms (ARQ retries) | 2–10 ms (FEC, no retries) |
| GCS jitter buffer + decode | 50–200 ms | 5–20 ms |
| Display (60 Hz) | 8–16 ms | 8–16 ms |
| **Total** | **~200–700 ms** | **~40–75 ms** |

Note: the remaining floor is set by sensor exposure and the display refresh rate. Use a
120 Hz display and 120 fps visible sensor to get under 40 ms.

## 3. Countering reflections / harsh environment

- **FEC instead of retransmission**: WFB-ng `k/n = 8/12` (tolerates 33 % packet loss with no
  retransmission delay). Raise `n` adaptively when the measured loss rises.
- **Intra-refresh (GDR)** instead of periodic IDR frames: no large I-frame bursts, so a lost
  packet heals within ~0.5 s with no freeze.
- **Slices**: 8 slices per frame, so a lost packet corrupts 1/8 of one frame only.
- **Spatial diversity + MIMO**: 2x2 MIMO on the aircraft, 2–4 antennas with maximal-ratio
  combining (MRC) at the ground station. COFDM radios (e.g. Doodle Labs Mesh Rider) tolerate
  multipath better than single-carrier radios.
- **Adaptive bitrate**: the Pi 5 reads link RSSI/loss (`tools/link_monitor.py`) and lowers VCU
  `target-bitrate` before the link saturates. Queuing at the radio is the main hidden
  latency source.
- **Thermal**: industrial K26 (I-grade), Pi CM5 rather than Pi 5 board, conformal coat,
  heater pad + thermostat for < -20 °C, heat-pipe to the airframe for > +50 °C.

## 4. Bill of materials (prototype)

| # | Item | Part | Notes |
|---|---|---|---|
| 1 | FPGA SoM | AMD Kria **K26 I-grade** (SK-KV260 for bench) | VCU: H.264/H.265 4K60 |
| 2 | Carrier | KV260 (bench) → custom carrier (flight) | MIPI x2, GbE, PCIe |
| 3 | Companion | Raspberry Pi 5 8 GB (bench) / **CM5** (flight) | MAVLink, AI, link adaptation |
| 4 | Visible camera | Sony IMX477/IMX678 MIPI module | 1080p60+, global shutter optional |
| 5 | Thermal camera | Teledyne FLIR Boson 640 (60 Hz) | **ITAR/EAR controlled at > 9 Hz** |
| 6 | Radio | WFB-ng + RTL8812AU/EU pair, or Doodle Labs Mesh Rider | FEC, no ARQ |
| 7 | GCS decoder | PC with NVIDIA GPU (NVDEC) or Jetson | HW H.265 decode |
| 8 | Power | 12 V → 5 V/5 A (Pi), 12 V (K26) DC-DC, wide-temp | |
| 9 | Enclosure | IP67 aluminium, thermal pads, heater | |

## 5. Repository layout

| Path | Purpose |
|---|---|
| `fpga/hls/` | `fusion_top` HLS kernel (thermal colormap + alpha blend) with a C-simulation testbench |
| `kria/stream_tx.sh` | VCU low-latency H.264/H.265 encode → RTP/UDP (or WFB-ng) |
| `ground/stream_rx.sh` | GCS low-latency receive + HW decode |
| `rpi5/mavlink-router.conf` | Telemetry routing on the Pi 5 |
| `tools/link_monitor.py` | RTP loss/jitter monitor for adaptive bitrate decisions |

## 6. Quick start

```bash
# 1. Fusion kernel C-simulation (any Linux, g++)
make -C fpga/hls test         # writes fused.ppm

# 2. Vitis HLS synthesis (on a Vitis 2023.2+ host)
cd fpga/hls && vitis_hls -f run_hls.tcl

# 3. On the Kria (PetaLinux / Ubuntu with VCU firmware loaded)
./kria/stream_tx.sh --codec h265 --host 192.168.1.10 --bitrate 8000

# 4. On the GCS
./ground/stream_rx.sh --codec h265

# 5. Link monitor (GCS side, mirror port)
python3 tools/link_monitor.py --port 5601
```

Bench test without hardware: `./kria/stream_tx.sh --test --sw ...` uses `videotestsrc` +
`x264enc`/`x265enc` so the full pipeline can be checked on a PC.

## 7. Measuring glass-to-glass latency

Point the camera at a screen showing a millisecond clock. Photograph the clock and the GCS display
together with a high-speed phone camera and subtract the two times. Repeat 20×, report p50/p95.
Run the test at minimum and maximum operating temperature.
