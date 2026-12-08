# 1. Executive Summary

This document describes the design, environmental threat analysis, mitigation strategy, build process, verification plan and expected results for a **low-latency, high-frame-rate EO + thermal fused video downlink**. The system runs on the **AMD Kria K26 SOM** (prototyped on the **KV260 Vision AI Starter Kit**), with a **Raspberry Pi 5 / CM5** as companion computer. It reuses the existing *Tri-Modal EO/IR Target Acquisition Platform* (`dualcam_dpu_v30` overlay). One EO camera and the FLIR Boson thermal camera are retained. The browser MJPEG stream is replaced with a **hardware H.264/H.265 encoder (VCU)** feeding a **forward-error-corrected (FEC) radio link** to the Ground Control Station (GCS).

**Key findings**

| # | Finding | Basis |
|---|---|---|
| 1 | **The design is projected to fit in the remaining FPGA resources.** The VCU is a hardened block. The new logic (thermal reader, fusion, VCU wrapper) needs an estimated 10–17 k LUTs, against 28.8 k safely usable. | Utilisation report of `dualcam_dpu_v30` (§5.4) |
| 2 | **Block RAM is the tightest resource** at 81.6 % now and an estimated 84–89 % after the change. It is manageable by placing buffers in UltraRAM/LUTRAM and removing the unused camera pipeline. | §5.4, Fig. 8 |
| 3 | **Glass-to-glass latency is projected to fall from ~160 ms (p50) to ~47 ms (p50)**, and **delivered resolution and frame rate rise from 640×360 at 20–30 fps to 1080p30 / 720p60 (EO) and 60 Hz (thermal)**. | Monte-Carlo model (§11) |
| 4 | **The dominant environmental threats are RF**: multipath, Fresnel blockage, interference and antenna nulls. Weather affects the link mainly through temperature, icing and power, not through 5.8 GHz attenuation. | §8 |
| 5 | **FEC + receive diversity + adaptive bitrate with a short transmit queue** keeps the frame rate at the target through simulated deep fades. In the same simulation, a fixed-bitrate Wi-Fi-style link stalls (59.8 vs 33.7 fps average; p95 latency 47 ms vs >1 s). | Simulation (§11.3) |
| 6 | **The KV260 kit uses a commercial-grade K26 (0–85 °C Tj) and the Raspberry Pi 5 board is rated about 0–50 °C ambient.** Neither suits extreme-climate flight. The flight build must use the **industrial K26 (−40 to 100 °C Tj)** and a **Pi CM5** on a custom carrier. | §8.3, Fig. 19 |

> **Status of evidence.** Sections marked **Measured** contain results obtained on the bench. Sections marked **Projected** are derived from analytical models and simulations whose assumptions are stated, and they must be confirmed by the test campaign in §10.

---

# 2. Scope and Objectives

## 2.1 Objectives

1. Deliver fused EO + thermal video from the aircraft to the GCS with the **minimum achievable glass-to-glass latency** (target ≤ 80 ms p95).
2. Raise the **delivered frame rate and resolution** (target ≥ 30 fps at 1080p EO, ≥ 60 fps at 720p EO / thermal).
3. Maintain usable video under **adverse environmental conditions**: multipath, interference, extreme temperatures, precipitation, dust and vibration.
4. Reuse the existing Kria K26 platform, AI pipeline and switching logic wherever possible.

## 2.2 Out of scope

Flight-control software, weapons or payload release functions, and certification activities. Certification-relevant test methods are referenced in §10.

## 2.3 Requirements

| ID | Requirement | Target | Verification |
|---|---|---|---|
| PR-01 | Glass-to-glass latency, nominal link | ≤ 60 ms p50, ≤ 80 ms p95 | Test T-01 |
| PR-02 | Glass-to-glass latency, degraded link (10 % loss) | ≤ 100 ms p95 | T-03 |
| PR-03 | Delivered frame rate (fused stream) | ≥ 30 fps 1080p or ≥ 60 fps 720p | T-02 |
| PR-04 | Frames corrupted or dropped, nominal link | ≤ 0.1 % | T-02 |
| PR-05 | Recovery after a 2 s link outage | ≤ 0.5 s to clean picture | T-04 |
| PR-06 | Codec | H.264 and H.265, selectable | Inspection |
| EN-01 | Operating temperature (air unit) | −30 °C to +55 °C ambient | T-06, T-07 |
| EN-02 | Ingress protection | IP65 minimum (IP67 goal) | T-09 |
| EN-03 | Vibration | No frame loss attributable to connectors | T-08 |
| RF-01 | Usable range, line of sight | ≥ 1.5 km at ≥ 10 dB fade margin (prototype antennas) | T-05 |
| FP-01 | FPGA LUT utilisation | ≤ 80 % | Vivado report |

---

# 3. Baseline: Existing Tri-Modal EO/IR Platform

The existing platform is a KV260-based target-acquisition system. Its key characteristics, taken from the platform documentation, are summarised here because they set the starting point for this build.

| Item | Baseline value |
|---|---|
| Cameras | IMX219 (EO-wide, 1640×1232 binned, 42.25 fps max), AR1335 (EO-narrow, 1080p30 via AP1302 ISP), FLIR Boson 640 (60 Hz, USB 3.0) |
| FPGA overlay | `dualcam_dpu_v30`: 2× MIPI CSI-2 Rx, IMX219 ISP (demosaic/gamma/CSC), 2× frame-buffer write, `thermal_proc` HLS IP, DPU B1152 |
| AI rate | ~2.05 fps per sensor (search), ~8.45 fps head track |
| Operator video | MJPEG over HTTP, 640×360, 20–30 fps, software-encoded on the A53 |
| PL utilisation | LUT 55.4 %, FF 38.9 %, **BRAM 81.6 %**, URAM 62.5 %, DSP 23.2 % |
| PS memory | 3.5 GiB DDR free, CMA 98.8 % free |

**Limitations addressed by this build**

* The **MJPEG stream needs roughly 10–20× the bitrate of H.264/H.265** for the same picture (Fig. 18). This forces 640×360 and makes it highly sensitive to link capacity.
* HTTP/TCP uses **retransmission**. Under packet loss, latency grows without bound instead of degrading gracefully (Fig. 14).
* Software JPEG encoding and composition load the A53 cores shared with the AI scheduler.
* The kit's commercial-grade K26 and the Pi 5 board do not cover the target climate envelope.

---

# 4. System Architecture

## 4.1 Overview

![Figure 1 – System architecture: airborne unit, RF link and ground control station](figures/fig01_system_architecture.png)

The system is partitioned so that **every frame-rate-critical stage runs in hardware** and **no video passes through the Raspberry Pi 5**, which has no hardware H.264/H.265 encoder.

| Element | Responsibility |
|---|---|
| EO camera (MIPI) | Visible imagery. AR1335 for 1080p30, or IMX219 in 1280×720 mode for 60 fps. |
| Thermal camera (Boson 640, USB 3.0) | 640×512 radiometric/AGC video at 60 Hz. |
| K26 programmable logic | Capture, ISP, thermal frame read, upscale, fusion, colour conversion, AI (DPU). |
| K26 VCU (hard block) | Low-latency H.264/H.265 encode with slices and gradual decoder refresh (GDR). |
| K26 A53 cores | GStreamer RTP packetisation, FEC framing (WFB-ng), overlay/AI orchestration. |
| Raspberry Pi 5 / CM5 | MAVLink routing, link-adaptation controller, optional analytics. |
| Radio | 5.8 GHz, 2×2 MIMO, broadcast/injection mode with FEC, no retransmission. |
| GCS | Diversity receive, FEC decode, small jitter buffer, hardware decode, display, link monitoring. |

## 4.2 Choice of the "network camera"

The term *network camera* can mean either a MIPI camera on the board or an Ethernet IP camera. The two options have very different latency:

| Option | Latency impact | Recommendation |
|---|---|---|
| **MIPI CSI-2 EO camera (AR1335 or IMX219)** | Pixels enter the PL directly; fusion and encoding are line/slice based. | **Recommended** |
| Ethernet IP camera | The camera's own encoder adds typically 50–150 ms, and the stream must be decoded (VCU decoder), fused and re-encoded, adding a further 1–2 frames. | Use only if the camera is fixed by other constraints. |

## 4.3 Data flow and timing

1. The EO sensor streams lines into the CSI-2 receiver and ISP (existing IP).
2. The latest complete Boson frame, captured over USB into CMA memory, is read by a new **thermal frame reader**. It is upscaled with a 2-tap bilinear filter and streamed alongside the EO pixels.
3. **`fusion_top`** applies AGC to the thermal counts, maps them through an ironbow palette and alpha-blends hot regions onto EO, at one pixel per clock or more.
4. The fused frame is written as NV12 with a **frame-buffer sync IP**, so the VCU can start encoding **before the frame is complete** (sub-frame latency mode).
5. The VCU emits NAL units **per slice** (8 slices per frame). GStreamer packetises them as RTP (1 200-byte MTU), and WFB-ng adds Reed-Solomon FEC.
6. At the GCS, the diversity receiver combines antennas. FEC recovers lost packets, a 10–30 ms jitter buffer absorbs timing variation, and a hardware decoder drives the display.
7. `link_monitor.py` reports loss, jitter and throughput to the Pi 5. The Pi 5 adjusts encoder bitrate and FEC ratio (§6.3).

---

# 5. FPGA Design

## 5.1 Modified PL datapath

![Figure 2 – Programmable-logic datapath of the modified overlay](figures/fig02_fpga_datapath.png)

## 5.2 New and modified IP

| IP | Function | Key parameters |
|---|---|---|
| Thermal frame reader | AXI-MM → AXI4-Stream, reads the most recent Boson frame from CMA | 64-bit, burst 256, triple-buffered in DDR |
| Bilinear upscaler | 640×512 → EO resolution | 2 line buffers (LUTRAM/URAM, not BRAM) |
| `fusion_top` (HLS) | AGC, ironbow palette, threshold, alpha blend, RGB→NV12 | II = 1, 2 pixels/clock at 300 MHz, AXI-Lite control |
| Frame-buffer write + sync IP | Sub-frame hand-off to VCU (`XLNXLL` memory) | NV12, 8 slice boundaries |
| VCU wrapper | Connects hardened VCU to PS/DDR | Encoder AXI masters through SmartConnect to HP ports |
| *Retained* | CSI-2 Rx, ISP path for the chosen EO camera, `thermal_proc`, DPU B1152 | Unchanged |
| *Removable* | Second CSI-2 Rx + frame-buffer write. If the IMX219 is dropped, its demosaic/gamma/CSC chain too. | Frees LUT and BRAM |

## 5.3 Fusion algorithm

For each output pixel with EO colour **v** and raw thermal count *t*:

* Normalised heat: *h* = clamp(255 · (*t* − *t*<sub>low</sub>) / (*t*<sub>high</sub> − *t*<sub>low</sub>), 0, 255). The division is replaced by a per-frame Q16 gain, so the pixel path has no divider.
* Palette: **p** = ironbow(*h*), implemented piecewise-linear with no lookup-table RAM.
* Blend: **o** = ((255 − *a*) · **v** + *a* · **p**) / 255, where *a* = α if *h* ≥ threshold, else 0.

All parameters (*t*<sub>low</sub>, *t*<sub>high</sub>, α, threshold, size) are AXI-Lite registers that can be updated per frame by the A53 or the Pi 5. Registration between EO and IR (scale, offset, small rotation) is applied in the reader's address generator using a one-off homography calibration. Parallax is negligible beyond ~20 m for a 5 cm sensor baseline.

## 5.4 Resource budget

![Figure 8 – PL utilisation, current vs projected (error bars show estimate range)](figures/fig08_fpga_utilisation.png)

| Resource | Available | Used now | New logic (est.) | Projected | Projected % |
|---|---|---|---|---|---|
| LUT | 117 120 | 64 890 | 10 000 – 17 000 | 74 890 – 81 890 | 64 – 70 % |
| FF | 234 240 | 91 039 | 12 000 – 24 000 | 103 039 – 115 039 | 44 – 49 % |
| BRAM (36 Kb) | 144 | 117.5 | 3 – 11 | 120.5 – 128.5 | **84 – 89 %** |
| URAM | 64 | 40 | 4 – 8 | 44 – 48 | 69 – 75 % |
| DSP48E2 | 1 248 | 290 | 15 – 30 | 305 – 320 | 24 – 26 % |

*The estimate excludes the resources freed by removing the second camera pipeline, so it is conservative.*

**BRAM mitigation, in order of preference**

1. Remove the unused CSI-2 receiver and frame-buffer write. If the AR1335 is retained, also remove the IMX219 ISP.
2. Map new line buffers and FIFOs to URAM or LUTRAM (`#pragma HLS BIND_STORAGE type=ram_2p impl=uram`).
3. Size the VCU encoder buffer in URAM, or disable it (slightly lower compression efficiency).
4. As a last resort, build the DPU with `RAM_USAGE_LOW`.

## 5.5 Memory bandwidth

| Stream | Approx. DDR traffic |
|---|---|
| EO 1080p60 NV12 write + VCU read | ~0.37 GB/s |
| VCU reference frames (read/write) | ~0.6 – 0.8 GB/s |
| Thermal 640×512 at 60 Hz (USB write + PL read) | ~0.08 GB/s |
| DPU (decoupled, ~2–8 fps) | ~0.5 – 1.5 GB/s burst |
| **Total** | **~1.6 – 2.8 GB/s** of ~19 GB/s theoretical (64-bit DDR4-2400) |

DDR bandwidth is therefore not a constraint. **HP-port allocation is**: the DPU, frame-buffer IPs and VCU masters must be distributed across HP0–HP3 to avoid head-of-line blocking (Risk R2).

## 5.6 VCU configuration (low-latency profile)

| Parameter | Value | Reason |
|---|---|---|
| `control-rate` | `low-latency` | Low-latency rate control with no large rate buffer |
| `gop-mode` | `low-delay-p` | No B-frames, so no reordering delay |
| `gdr-mode` | `horizontal` | Intra refresh spread over frames, no IDR bursts |
| `num-slices` | 8 | Loss confined to 1/8 frame; slice-level output |
| `cpb-size` / `initial-delay` | 500 / 250 ms (tune lower) | Small decoder buffer |
| Memory | `XLNXLL` + sync IP | Sub-frame encode start |
| Bitrate | 2–12 Mb/s (adaptive) | Matched to link capacity |

---

# 6. Software Design

## 6.1 Kria (A53, Linux)

* GStreamer pipeline: `v4l2src (fused NV12) → omxh265enc / omxh264enc → h26xparse → rtph26xpay → udpsink → wfb_tx`. The prototype script is `kria/stream_tx.sh`.
* The existing `tri_modal_switch.py` AI scheduler and switching FSM are retained. AI runs on a **separate copy of the frames**, so video never waits for the DPU.
* The radio transmit queue is limited to ~50 ms (`tc qdisc` / WFB-ng queue size). This is critical (§11.3).

## 6.2 Raspberry Pi 5 / CM5

* `mavlink-router` routes telemetry between the flight controller and the GCS.
* A link-adaptation controller consumes link reports (5 Hz) and sets the encoder bitrate, FEC ratio and resolution via the Kria's control socket.
* Optional analytics that are not latency-critical.

## 6.3 Link-adaptation state machine

![Figure 3 – Link-adaptation state machine executed on the Pi 5](figures/fig03_adaptation_fsm.png)

The controller cuts bitrate quickly (within 200 ms) and raises it slowly (+5 % every 2 s). This avoids oscillation while still reacting before the radio queue fills. The bitrate budget always **includes FEC overhead**: video rate = 0.7 × capacity × k/n.

## 6.4 Ground Control Station

* `ground/stream_rx.sh`: RTP receive → `rtpjitterbuffer latency=10–30 ms drop-on-latency` → hardware decode (NVDEC/VA-API) → display.
* `tools/link_monitor.py`: reports packet loss, reordering, RFC 3550 jitter and throughput once per second.
* Display at 120–144 Hz where possible to reduce display latency.

---

# 7. Communication Link Design

## 7.1 Link budget

![Figure 9 – 5.8 GHz link budget vs distance](figures/fig09_link_budget.png)

Assumptions: EIRP 26 dBm (23 dBm conducted + 3 dBi air antenna), 10 dBi GCS antenna, 3 dB cable/connector/airframe losses. With a **10 dB fade margin**, the usable range is about **1.6 km at MCS1** (~13 Mb/s PHY), 0.9 km at MCS3 and 0.4 km at MCS5. Every +6 dB of antenna gain doubles range, so a 16–19 dBi tracking antenna at the GCS extends MCS1 range to about 3–4.5 km. **The legal EIRP limit for the band and country must be verified (Risk R7).**

## 7.2 Multipath and reflections

![Figure 10 – Two-ray ground-reflection model at 5.8 GHz, drone at 30 m](figures/fig10_two_ray_multipath.png)

Over smooth surfaces such as water, wet ground, salt flats or runways, the reflected ray is almost equal in strength and opposite in phase to the direct ray. This produces **nulls of 20–30 dB** at specific distances. They move as the aircraft moves, so they appear as **packet-loss bursts lasting tens to hundreds of milliseconds**.

**Mitigations:** raise the GCS antenna (this moves and narrows the nulls); use **spatial diversity** with two antennas separated vertically by ≥ 10 λ (≈ 0.5 m at 5.8 GHz); use **circular polarisation**, where a single reflection reverses handedness and is rejected by ~15–20 dB; use **OFDM/COFDM** (multipath within the guard interval is harmless); use **FEC** for the residual loss.

## 7.3 Fresnel-zone clearance

![Figure 11 – First Fresnel-zone radius at link midpoint](figures/fig11_fresnel.png)

At 5.8 GHz over 2 km, the first Fresnel-zone radius at the midpoint is ~5.1 m. At least 60 % (~3 m) must be clear of terrain, trees and structures, so **low-altitude flight at range or a ground-level GCS antenna causes additional loss** even with visual line of sight.

## 7.4 Receive diversity

![Figure 12 – Rayleigh-fading outage probability vs fade margin](figures/fig12_diversity_outage.png)

For 0.1 % outage in Rayleigh fading, a single antenna needs ~30 dB of margin, **2-branch MRC needs ~13.5 dB** and **4-branch MRC needs ~3.7 dB**. Diversity is therefore the single most effective hardware mitigation against multipath.

## 7.5 Forward error correction vs retransmission

![Figure 13 – Frame error probability vs packet loss, with and without FEC](figures/fig13_fec_frame_error.png)

At 8 Mb/s and 1080p60, a frame is ~14 RTP packets (2 FEC blocks of k = 8).

| Packet loss | No FEC | FEC 8/12 | FEC 8/16 | FEC 8/20 |
|---|---|---|---|---|
| 5 % | 51 % frames hit | 3.7 × 10⁻⁴ | 3.2 × 10⁻⁸ | ≈ 0 |
| 10 % | 77 % | 8.6 × 10⁻³ | 1.2 × 10⁻⁵ | ≈ 0 |
| 15 % | 90 % | 4.7 × 10⁻² | 3.2 × 10⁻⁴ | 1.1 × 10⁻⁶ |
| 20 % | 96 % | 1.4 × 10⁻¹ | 3.0 × 10⁻³ | 3.0 × 10⁻⁵ |

*Model assumes independent losses. Burst losses require interleaving across FEC blocks or larger blocks (k = 16–32), at the cost of ~1 ms per extra block of latency.*

![Figure 14 – Per-packet air latency: ARQ vs FEC](figures/fig14_arq_vs_fec.png)

Retransmission (standard Wi-Fi/TCP) keeps the picture intact but makes **latency grow with loss**. FEC keeps **latency constant** and trades a fixed bandwidth overhead (50 % for 8/12) for loss tolerance. For live control video, constant latency is preferred.

## 7.6 Codec and bitrate

![Figure 18 – Approximate bitrate required by codec and format](figures/fig18_bitrate_codec.png)

H.265 needs roughly 35–40 % less bitrate than H.264 at equal quality, which buys fade margin or FEC overhead. H.264 has lower decoder complexity and wider GCS support. **Both are supported; H.265 is the default and H.264 the fallback.**

---

# 8. Environmental and Operational Threat Analysis

![Figure 4 – Map of causes, effects on the link/system, and mitigations in this build](figures/fig04_threat_mitigation_map.png)

## 8.1 Radio-frequency environment

| Threat | Mechanism | Effect at GCS | Severity | Mitigation in this build |
|---|---|---|---|---|
| Multipath / reflections (water, wet ground, metal roofs, urban canyons) | Destructive interference, deep nulls (Fig. 10) | Loss bursts, frozen or corrupted slices | **High** | Diversity + MRC, circular polarisation, OFDM, FEC, raised GCS mast |
| Fresnel-zone obstruction (terrain, trees, low flight) | Diffraction loss 6–20 dB | Reduced capacity, sustained loss | **High** | Mast, flight-altitude planning, link budget margin, adaptive bitrate |
| Wet foliage | Strong absorption at 5.8 GHz | Sudden capacity drop | **High** | Altitude/route planning, survival mode (thermal-only, low bitrate) |
| Antenna pattern nulls / airframe shadowing (bank, yaw) | Gain drops 10–20 dB at certain attitudes | Periodic loss bursts | **High** | 2×2 MIMO with antennas on opposite sides, CP antennas, GDR recovery |
| Co-channel interference (Wi-Fi, other UAS) | Collisions, raised noise floor | Loss, jitter | **High** | 5.8 GHz channel scan, narrow 10/20 MHz channels, FEC, adaptive FSM |
| Self-interference (USB 3.0 noise near 2.4 GHz, DDR, ESCs) | Raised noise floor at the air receiver | Reduced uplink, telemetry loss | Medium | Shielded USB 3.0 cable and ferrites, video on 5.8 GHz, separation and grounding |
| Intentional jamming | Noise floor dominated by jammer | Loss of link | Medium (mission-dependent) | Directional GCS antenna, frequency agility, return-to-home failsafe |
| Range / path loss | Free-space loss (Fig. 9) | Lower MCS, capacity < bitrate | Medium | Tracking antenna, adaptive bitrate, H.265 |
| Rain at 5.8 GHz | ~0.1 dB/km in heavy rain | Negligible on the link itself | Low | None needed (see icing / ingress) |
| Fog / humidity | Negligible absorption below 10 GHz | None on RF; condensation in connectors | Low | Sealed, desiccated connectors |

## 8.2 Climatic environment

| Threat | Mechanism | Effect | Severity | Mitigation |
|---|---|---|---|---|
| **High ambient / solar load** | SoC junction temperature rises; radio PA reduces power; Pi 5 throttles | Encoder slow-down, lower transmit power, resets | **High** | Industrial K26, conduction path to airframe via heat-pipe, reflective enclosure, temperature telemetry and pre-emptive bitrate reduction |
| **Low ambient (< −10 °C)** | Battery internal resistance rises → voltage sag; commercial parts out of range | Brown-outs, resets, link loss | **High** | Pre-heated/insulated batteries, wide-input DC-DC with hold-up, heater pad with thermostat, I-grade parts |
| Icing / snow on antennas | Detuning, added loss | Range reduction | Medium | Radome, hydrophobic coating, antenna placement away from prop wash |
| Thermal shock (hangar → field) | Condensation inside enclosure | Corrosion, intermittent faults | Medium | Desiccant, breather vent with membrane, conformal coating |
| Low pressure (altitude) | Reduced convective cooling | Higher temperatures | Low–Medium | Conduction cooling (not reliant on air), derating |
| Rain / water ingress | Shorts, corrosion | Failure | Medium | IP67 enclosure, sealed connectors |
| Sand / dust | Abrasion, blocked cooling, static discharge | Overheating, connector faults | Medium | Sealed enclosure (no fans), ESD protection on external I/O |

## 8.3 Temperature compliance of selected parts

![Figure 19 – Operating temperature ranges vs mission envelope](figures/fig19_temperature.png)

The KV260's commercial-grade K26 and the Raspberry Pi 5 board **do not cover the −30 °C to +55 °C mission envelope**. They are suitable for bench development only. The flight configuration uses the **K26 industrial grade** on a custom or industrial carrier, and the **Raspberry Pi CM5**. All values must be verified against current datasheets.

## 8.4 Mechanical environment

| Threat | Effect | Mitigation |
|---|---|---|
| Vibration (motors/propellers) | Intermittent MIPI/USB connections, camera micro-motion that raises encoded bitrate | Locking connectors, strain relief, elastomeric isolators on the camera and SOM mounts, potting of critical cables |
| Shock (landing) | Connector unseating, SD-card dislodging | eMMC instead of SD for the flight build, retention clips |
| Gimbal motion / rapid manoeuvres | High-motion content → bitrate overshoot | CBR low-latency rate control, adaptive bitrate |

## 8.5 Scene and sensor effects

| Threat | Effect | Mitigation |
|---|---|---|
| High-entropy scenes (rain, snow, smoke, foliage in wind) | Encoder needs more bits; CBR lowers quality or overshoots | CBR low-latency mode, bitrate headroom (0.7 × capacity) |
| Thermal saturation (sun, fires) | Washed-out fusion | Per-frame AGC window from histogram, hot-spot threshold |
| Boson flat-field correction (FFC) events | ~0.5 s thermal freeze | Schedule FFC when not tracking; display FFC indicator |
| EO/IR timing skew (USB thermal path is 1–2 frames late) | Mis-registration of moving objects | Timestamp alignment; MIPI/CMOS Boson interface option for the flight build |
| Low light / glare | Poor EO image | Fusion weighting shifts towards thermal automatically |

## 8.6 Ground Control Station environment

| Threat | Effect | Mitigation |
|---|---|---|
| GCS laptop thermal throttling in sun | Decoder drops frames even with a perfect link | Hardware decoding, sunshade, cooled enclosure |
| Cold LCD response | Smearing, effective latency increase | Heated display or rugged sunlight-readable display |
| Operator raising brightness | Higher GCS heat load | High-nit display |
| Antenna placement near vehicles/buildings | Local multipath | Mast ≥ 3 m, clear surroundings |

## 8.7 Programme, regulatory and security factors

| Factor | Effect | Mitigation |
|---|---|---|
| RF power / band regulations (varies by country) | Limits EIRP and thus range | Verify national rules; select band and power accordingly |
| Export control of thermal cores (> 9 Hz) | Supply and deployment restrictions | Confirm ECCN with the supplier; plan licences or use 9 Hz variant where acceptable |
| Link security | Interception or spoofing of video/telemetry | WFB-ng built-in encryption (key pair); signed MAVLink 2 |
| Component supply | Lead time for K26-I, Boson | Early procurement, second-source radio options |

---

# 9. Build Process

![Figure 5 – Build and verification flow](figures/fig05_build_process.png)

## 9.1 Step-by-step procedure

**Phase 1 – Baseline (1 week)**

1. Measure the existing system's glass-to-glass latency, delivered fps and CPU load with the method in §10.2. These are the reference numbers for all later comparisons.

**Phase 2 – HLS IP (3 weeks)**

2. Run C-simulation of `fusion_top` (`make -C fpga/hls test`; **already passing**, §11.1).
3. Extend the kernel to 2 pixels/clock and RGB→NV12 output; add the bilinear upscaler and thermal reader as HLS kernels.
4. `vitis_hls -f run_hls.tcl`: synthesis, C/RTL co-simulation, export as IP. Check II = 1 and BRAM count in the synthesis report.

**Phase 3 – Vivado integration (4 weeks)**

5. Open the existing `kv260_v30.xpr` block design. Remove the unused CSI-2 receiver, frame-buffer write and, if applicable, the IMX219 ISP.
6. Add the **Zynq UltraScale+ VCU** IP (encoder only, low-latency mode, encoder buffer in URAM), the new HLS IPs and the frame-buffer **sync IP**.
7. Assign AXI masters across HP0–HP3. Connect interrupts and clocks (300 MHz video, VCU PLL reference).
8. Re-run the Vitis `v++` link with the DPU.

**Phase 4 – Closure (2 weeks)**

9. Close timing at 300 MHz. Confirm LUT ≤ 80 % and BRAM within budget; iterate on §5.4 mitigations if not.

**Phase 5 – Overlay and OS image (1 week)**

10. Package `bit.bin`, `dtbo` (with VCU, sync IP and V4L2 nodes) and `xclbin` as a new `xmutil` app. Load the VCU firmware and the `allegro`/`al5e` drivers.

**Phase 6 – Software (3 weeks)**

11. Bring up `kria/stream_tx.sh` with `omxh26xenc`. Integrate WFB-ng (transmit queue ≤ 50 ms) and encryption keys.
12. Implement the Pi 5 link-adaptation FSM (§6.3), fed by `tools/link_monitor.py`.
13. Configure `ground/stream_rx.sh` with hardware decode on the GCS.

**Phase 7 – Bench verification (2 weeks)**, **Phase 8 – environmental tests (2 weeks)**, **Phase 9 – field trials (3 weeks)**: see §10.

## 9.2 Schedule

![Figure 20 – Indicative development schedule](figures/fig20_gantt.png)

## 9.3 Toolchain

| Tool | Version (minimum) | Use |
|---|---|---|
| Vivado / Vitis / Vitis HLS | 2022.2 (matches existing `xilinx-kv260-starterkit-20222` image) | PL design, DPU link, HLS |
| PetaLinux or Ubuntu 22.04 for Kria | 2022.2 | OS, VCU drivers, `xmutil` |
| GStreamer + `gst-omx` (Xilinx VCU) | 1.18+ | Encode pipeline |
| WFB-ng | 23.x+ | FEC radio link |
| mavlink-router | current | Telemetry |
| GStreamer + NVDEC/VA-API on GCS | 1.20+ | Decode |

---

# 10. Verification and Test Plan

## 10.1 Test configuration

![Figure 6 – Bench / chamber test configuration for latency and link testing](figures/fig06_test_setup.png)

## 10.2 Glass-to-glass latency method

A reference display shows a millisecond counter (or a 240 Hz LED sequence). The air unit's camera views it, and a high-speed camera (240–960 fps) records the reference and the GCS display in the same frame. Latency is the difference between the two readings. Take **at least 200 samples** per configuration and report p50/p95/p99.

## 10.3 Test cases

| ID | Test | Conditions | Pass criterion |
|---|---|---|---|
| T-01 | Latency, nominal | Cabled RF, 30 dB attenuation | p50 ≤ 60 ms, p95 ≤ 80 ms |
| T-02 | Frame rate / integrity | 30 min continuous | ≥ target fps, ≤ 0.1 % bad frames |
| T-03 | Loss injection | Channel emulator, 5/10/15/20 % random and bursty loss | p95 ≤ 100 ms at 10 %; FSM transitions as designed |
| T-04 | Outage recovery | 2 s full outage | Clean picture ≤ 0.5 s after restore |
| T-05 | Range / multipath | Over land and over water, 30 m and 60 m AGL | RF-01; loss log vs distance compared with Fig. 10 |
| T-06 | High temperature (MIL-STD-810H Method 501.7) | +55 °C operating, 4 h | No throttling-induced fps loss |
| T-07 | Low temperature (Method 502.7) | −30 °C cold start and operation | Boot ≤ 120 s, meets T-01 |
| T-08 | Vibration (Method 514.8, UAS profile) | 3 axes, 1 h/axis, streaming | No frame drops attributable to the unit |
| T-09 | Rain / dust (Methods 506.6, 510.7) | As per IP65/IP67 | No ingress, function maintained |
| T-10 | Humidity / thermal shock (Methods 507.6, 503.7) | Cycles as per method | No condensation faults |
| T-11 | EMC self-compatibility | All systems on, USB 3.0 active | Telemetry and video PER unchanged versus USB 3.0 off |
| T-12 | Resource/timing | Vivado reports | FP-01 met; timing met at all corners |

---

# 11. Results

## 11.1 Results obtained to date (**Measured**)

| Item | Result |
|---|---|
| `fusion_top` C-simulation (320×240, synthetic EO ramp + thermal hot spot) | **PASS**. TUSER/TLAST framing correct for all 76 800 pixels; cold background passed through unchanged (`070707`); hot-spot centre blended to near-white (`e7e7e5`) |
| End-to-end software pipeline (loopback, x264/x265, 1280×720@30) | **H.264: 119 frames decoded in ~4 s** (≈ 30 fps, full rate); **H.265: 0 % packet loss**, ~2.1 Mb/s, jitter < 2 ms |
| Link monitor | Correct loss/jitter/throughput reports on live RTP |
| Script static analysis | `shellcheck` clean |

![Figure 22 – Output of the fusion kernel C-simulation](figures/fig22_fusion_csim.png)

*These bench results validate the functional correctness of the fusion logic and the streaming chain. They do not yet include the VCU, the radio or the K26 hardware.*

## 11.2 Projected latency (**Projected**, Monte-Carlo)

![Figure 7 – Latency budget by stage (midpoint estimates)](figures/fig07_latency_budget.png)

![Figure 16 – Projected glass-to-glass latency distribution](figures/fig16_latency_cdf.png)

| Configuration | p50 | p95 |
|---|---|---|
| Current tri-modal (MJPEG/HTTP) | ~157 ms | ~261 ms |
| Pi 5 software encode | ~326 ms | ~531 ms |
| **Proposed (K26 VCU + FEC)** | **~47 ms** | **~58 ms** |

The remaining latency floor is dominated by **sensor exposure/readout (one frame)** and **display refresh**. Moving to 120 fps sensors and a 120–144 Hz display is the only way to go significantly below ~40 ms.

## 11.3 Projected behaviour under adverse conditions (**Projected**, simulation)

![Figure 15 – 180 s simulated flight with a deep multipath fade and an interference burst](figures/fig15_adaptive_sim.png)

| Metric (180 s scenario) | Fixed bitrate, deep queue | **Adaptive + FEC + 50 ms queue** |
|---|---|---|
| Average good frames / s | 33.7 | **59.8** |
| Good frames / s during deep fade | 0.9 | **59.0** (at reduced bitrate/quality) |
| p95 glass-to-glass latency | > 1 000 ms | **47 ms** |

The simulation shows the most important single result of this study. **When link capacity falls below the video bitrate, a deep transmit queue converts the shortfall into seconds of latency and a stalled picture, and the link never recovers if capacity stays low.** Matching the bitrate to capacity (with FEC overhead included) and keeping the queue short keep latency flat and the frame rate at target, at the cost of temporarily lower picture quality.

*Simulation assumptions: capacity estimate lagged by 200 ms, independent packet loss of 0.8 % nominal / 18 % in fade / 10 % in interference, FEC per §7.5, frames later than 250 ms are counted as dropped.*

## 11.4 Projected frame rate and resolution

![Figure 17 – Delivered frame rate and pixel throughput](figures/fig17_framerate.png)

The proposed build delivers **~8–11× the pixel throughput** of the current 640×360, 20–30 fps web stream (62 MP/s at 1080p30, 55 MP/s at 720p60, versus ~6 MP/s), plus the thermal channel at its native 60 Hz.

## 11.5 Summary of expected outcomes

| Requirement | Expected | Confidence |
|---|---|---|
| PR-01 latency ≤ 80 ms p95 | ~58 ms | Medium-high: confirm with T-01 |
| PR-03 ≥ 30 fps 1080p / 60 fps 720p | Sensor-limited: 30 / 60 fps | High |
| PR-04 ≤ 0.1 % bad frames | Met up to ~5 % loss with 8/12; ~15 % with 8/16 | Medium: burst loss to be tested (T-03) |
| RF-01 ≥ 1.5 km | ~1.6 km (10 dBi); 3–4.5 km with tracking antenna | Medium: site-dependent |
| EN-01 −30…+55 °C | Only with K26-I, CM5 and thermal design | Medium: T-06/T-07 |
| FP-01 LUT ≤ 80 % | ~64–70 % | High |

---

# 12. Risk Register

![Figure 21 – Risk matrix before mitigation](figures/fig21_risk_matrix.png)

| ID | Risk | L | I | Mitigation | Residual |
|---|---|---|---|---|---|
| R1 | BRAM shortfall after adding new IP | 3 | 3 | Remove unused camera path; URAM/LUTRAM buffers; DPU low-RAM | Low |
| R2 | HP-port contention causes frame drops | 2 | 4 | Distribute masters over HP0–HP3; QoS settings; verify with AXI performance monitor | Low |
| R3 | KV260 / Pi 5 board out of temperature range in flight | 4 | 4 | K26-I + CM5 on custom carrier; thermal design; chamber tests | Low |
| R4 | Deep multipath over water / flat terrain | 4 | 3 | Diversity, CP antennas, mast, FEC 8/16, adaptive FSM | Medium |
| R5 | USB 3.0 self-interference | 3 | 2 | Shielding, ferrites, 5.8 GHz video, T-11 | Low |
| R6 | Thermal camera export restrictions | 3 | 4 | Early ECCN confirmation, licences, 9 Hz fallback | Medium |
| R7 | RF power limits reduce range | 3 | 3 | Higher-gain GCS antenna, licensed band if needed | Medium |
| R8 | Link interception / spoofing | 2 | 4 | WFB-ng encryption, MAVLink 2 signing | Low |
| R9 | Cold battery voltage sag → brown-out | 3 | 4 | Battery heating, DC-DC hold-up, low-voltage telemetry | Low |

L = likelihood, I = impact (1–5), before mitigation.

---

# 13. Bill of Materials (prototype → flight)

| # | Item | Prototype | Flight | Notes |
|---|---|---|---|---|
| 1 | FPGA SOM | KV260 kit (K26 C-grade) | **K26 I-grade** on custom/industrial carrier | VCU on both |
| 2 | Companion computer | Raspberry Pi 5 8 GB | **Raspberry Pi CM5** + carrier | Wider temperature range |
| 3 | EO camera | AR1335 (existing) or IMX219 | Same, ruggedised lens mount | MIPI CSI-2 |
| 4 | Thermal camera | FLIR Boson 640 60 Hz (USB) | Boson 640 (CMOS/MIPI interface option) | Export-controlled |
| 5 | Radio (air) | 2× RTL8812AU/EU (WFB-ng) | WFB-ng or COFDM MIMO radio | FEC, no ARQ |
| 6 | Antennas (air) | 2× CP omni, opposite sides | Same, radome-protected | Circular polarisation |
| 7 | GCS receiver | 2× RTL8812 + 2 antennas, mast | 2–4 branch diversity, tracking antenna 16–19 dBi | MRC/selection |
| 8 | GCS computer | Laptop with NVIDIA GPU | Rugged PC / Jetson + sunlight-readable display | HW decode |
| 9 | Power | Bench supplies | Wide-input DC-DC with hold-up, battery heater | −30 °C operation |
| 10 | Enclosure | Open frame | IP67 aluminium, heat-pipe, heater pad, breather | Conduction-cooled |

---

# 14. Conclusions

1. **Feasibility.** The existing KV260 tri-modal platform is projected to have enough programmable-logic headroom to add hardware fusion and to use the on-chip VCU encoder. BRAM is the only tight resource and has clear mitigations.
2. **Performance.** Moving from software MJPEG over TCP to VCU H.264/H.265 over an FEC radio link is projected to reduce glass-to-glass latency by a factor of ~3, to ~47 ms p50, and to raise delivered resolution and frame rate to the sensors' native limits.
3. **Robustness.** Environmental degradation enters the video chain almost entirely through **packet loss, jitter and capacity shortfall**. The combination of receive diversity, circular polarisation, FEC, slices with GDR, a short transmit queue and adaptive bitrate addresses each of these, as shown in Figs. 4, 12, 13 and 15.
4. **Hardware grade.** The development kit parts are not suitable for the target climate. The flight build must use industrial-grade parts with a conduction-cooled, sealed enclosure.
5. **Next step.** Execute Phases 1–4 (baseline measurement and FPGA integration). This converts the projected resource and latency figures into measured results before committing to the flight hardware.

---

# Appendix A – Model Assumptions

| Model | Key assumptions |
|---|---|
| Latency budget / Monte Carlo | Per-stage distributions centred on the ranges in Fig. 7; independent stages; uniform display phase 0–16.7 ms |
| Link budget | Free-space path loss; EIRP 26 dBm; GCS 10 dBi; 3 dB losses; typical 802.11 MCS sensitivities (20 MHz) |
| Two-ray | Flat reflecting surface; reflection coefficient −0.95 (water) and −0.4 (dry ground); drone 30 m, GCS 1.5 m |
| Diversity | Rayleigh fading, independent branches, ideal MRC |
| FEC | Reed-Solomon erasure code, independent packet loss, 14 packets/frame |
| Adaptive simulation | 60 fps, capacity random walk + two scripted events, 200 ms measurement lag, 250 ms lateness threshold |
| Resource estimate | Typical HLS/IP utilisation for comparable blocks; excludes resources freed by removing the second camera path |

All figures are regenerated by `docs/make_figures.py`.

# Appendix B – Glossary

| Term | Meaning |
|---|---|
| AGC | Automatic gain control (mapping raw thermal counts to display range) |
| ARQ | Automatic repeat request (retransmission) |
| CBR | Constant bitrate |
| CMA | Contiguous memory allocator (Linux DMA memory pool) |
| CP | Circular polarisation |
| DPU | Deep-learning processing unit (AMD Vitis AI accelerator) |
| FEC | Forward error correction |
| GDR | Gradual decoder refresh (intra refresh) |
| HLS | High-level synthesis |
| MCS | Modulation and coding scheme |
| MRC | Maximal-ratio combining |
| PL / PS | Programmable logic / processing system (Zynq) |
| VCU | Video codec unit (hardened H.264/H.265 codec in Zynq UltraScale+ EV) |
| WFB-ng | Wifibroadcast next generation (open-source FEC video link) |

# Appendix C – References

1. AMD, *Kria K26 SOM Data Sheet* (DS987) and *KV260 Vision AI Starter Kit User Guide* (UG1089).
2. AMD, *H.264/H.265 Video Codec Unit LogiCORE IP Product Guide* (PG252).
3. AMD, *Zynq UltraScale+ MPSoC VCU TRD* – low-latency design examples.
4. AMD, *DPUCZDX8G for Zynq UltraScale+ MPSoCs Product Guide* (PG338).
5. Teledyne FLIR, *Boson Product Datasheet* and Electronic Interface Control Document.
6. Raspberry Pi Ltd, *Raspberry Pi 5 Product Brief* and *Compute Module 5 Datasheet*.
7. WFB-ng project documentation, github.com/svpcom/wfb-ng.
8. US DoD, *MIL-STD-810H Environmental Engineering Considerations and Laboratory Tests*.
9. ITU-R P.838 (rain attenuation) and ITU-R P.526 (diffraction / Fresnel zones).
10. Internal: *Tri-Modal EO/IR Autonomous Surveillance & Target Acquisition Platform (Kria KV260)* documentation.
