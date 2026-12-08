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


# Appendix D – Raw Model Outputs
Verbatim output of `docs/make_figures.py` (file `docs/figures/model_results.txt`). All values are *projected* from the models in Appendix A unless stated as measured in §11.1.
```text
pkts_per_frame=14 blocks=2
sim_fix_fps=33.70
sim_ad_fps=59.76
sim_fix_p95=1030.31
sim_ad_p95=47.00
sim_fix_fade_fps=0.85
sim_ad_fade_fps=58.95
mc_cur_p50=157.0 mc_cur_p95=261.1
mc_pi_p50=325.9 mc_pi_p95=530.8
mc_pr_p50=46.8 mc_pr_p95=57.9

```

# Appendix E – Repository README and Quick Start
## Low-Latency Thermal + Visible Fusion Downlink (FPGA + Raspberry Pi 5)

Goal: lowest glass-to-glass latency and highest frame rate from drone cameras to the
Ground Control Station (GCS), robust to multipath/reflections and extreme climates.

### 1. Block diagram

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

### 2. Latency budget (1080p60, target)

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

### 3. Countering reflections / harsh environment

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

### 4. Bill of materials (prototype)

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

### 5. Repository layout

| Path | Purpose |
|---|---|
| `fpga/hls/` | `fusion_top` HLS kernel (thermal colormap + alpha blend) with a C-simulation testbench |
| `kria/stream_tx.sh` | VCU low-latency H.264/H.265 encode → RTP/UDP (or WFB-ng) |
| `ground/stream_rx.sh` | GCS low-latency receive + HW decode |
| `rpi5/mavlink-router.conf` | Telemetry routing on the Pi 5 |
| `tools/link_monitor.py` | RTP loss/jitter monitor for adaptive bitrate decisions |

### 6. Quick start

```bash
## 1. Fusion kernel C-simulation (any Linux, g++)
make -C fpga/hls test         # writes fused.ppm

## 2. Vitis HLS synthesis (on a Vitis 2023.2+ host)
cd fpga/hls && vitis_hls -f run_hls.tcl

## 3. On the Kria (PetaLinux / Ubuntu with VCU firmware loaded)
./kria/stream_tx.sh --codec h265 --host 192.168.1.10 --bitrate 8000

## 4. On the GCS
./ground/stream_rx.sh --codec h265

## 5. Link monitor (GCS side, mirror port)
python3 tools/link_monitor.py --port 5601
```

Bench test without hardware: `./kria/stream_tx.sh --test --sw ...` uses `videotestsrc` +
`x264enc`/`x265enc` so the full pipeline can be checked on a PC.

### 7. Measuring glass-to-glass latency

Point the camera at a screen showing a millisecond clock. Photograph the clock and the GCS display
together with a high-speed phone camera and subtract the two times. Repeat 20×, report p50/p95.
Run the test at minimum and maximum operating temperature.


# Appendix F – Prototype Source Code Listings
Complete source of the prototype referenced in §5–§10. Verified on the bench: HLS C-simulation passes (`make -C fpga/hls test`), shell scripts are shellcheck-clean, and the software-encode loopback (`stream_tx.sh --sw --test` → `stream_rx.sh`) decodes H.264/H.265 end to end.

## HLS fusion kernel

### `fpga/hls/fusion.h` {: .file }

```cpp
#pragma once
#include <cstdint>

#ifdef USE_HLS_SHIM
#include "hls_shim.h"
#else
#include <ap_axi_sdata.h>
#include <hls_stream.h>
#endif

// AXI4-Stream video (UG934): TUSER[0] = start of frame, TLAST = end of line.
// Visible / output pixels: 24-bit RGB packed as R[23:16] G[15:8] B[7:0].
// Thermal pixels: 16-bit radiometric counts (e.g. FLIR Boson Y16), already
// scaled to the visible resolution and registered by the VPSS upstream.
typedef ap_axiu<24, 1, 0, 0> rgb_pkt;
typedef ap_axiu<16, 1, 0, 0> thm_pkt;

constexpr int MAX_W = 3840;
constexpr int MAX_H = 2160;

// Register map (AXI4-Lite), all updatable per frame by the Pi 5 / A53:
//   width, height : active frame size
//   t_low, t_high : thermal AGC window in raw counts (t_high > t_low)
//   alpha         : thermal overlay opacity 0..255
//   hot_thresh    : overlay only pixels with normalised heat >= hot_thresh
//                   (0 = overlay everywhere, e.g. 180 = hot spots only)
void fusion_top(hls::stream<rgb_pkt>& vis_in, hls::stream<thm_pkt>& thm_in,
                hls::stream<rgb_pkt>& out, uint16_t width, uint16_t height,
                uint16_t t_low, uint16_t t_high, uint8_t alpha,
                uint8_t hot_thresh);
```

### `fpga/hls/fusion.cpp` {: .file }

```cpp
#include "fusion.h"

static inline uint8_t clamp_u8(int v) {
  return v < 0 ? 0 : (v > 255 ? 255 : static_cast<uint8_t>(v));
}

// Ironbow-style palette: black -> blue/purple -> red -> orange -> yellow -> white.
// Piecewise-linear, so no BRAM LUT is needed.
static void ironbow(uint8_t v, uint8_t& r, uint8_t& g, uint8_t& b) {
#pragma HLS INLINE
  int x = v;
  if (x < 64) {
    r = clamp_u8(x * 2);
    g = 0;
    b = clamp_u8(x * 3);
  } else if (x < 128) {
    r = clamp_u8(128 + (x - 64) * 2);
    g = 0;
    b = clamp_u8(192 - (x - 64) * 3);
  } else if (x < 192) {
    r = 255;
    g = clamp_u8((x - 128) * 3);
    b = 0;
  } else {
    r = 255;
    g = clamp_u8(192 + (x - 192));
    b = clamp_u8((x - 192) * 4);
  }
}

void fusion_top(hls::stream<rgb_pkt>& vis_in, hls::stream<thm_pkt>& thm_in,
                hls::stream<rgb_pkt>& out, uint16_t width, uint16_t height,
                uint16_t t_low, uint16_t t_high, uint8_t alpha,
                uint8_t hot_thresh) {
#pragma HLS INTERFACE mode = axis port = vis_in
#pragma HLS INTERFACE mode = axis port = thm_in
#pragma HLS INTERFACE mode = axis port = out
#pragma HLS INTERFACE mode = s_axilite port = width
#pragma HLS INTERFACE mode = s_axilite port = height
#pragma HLS INTERFACE mode = s_axilite port = t_low
#pragma HLS INTERFACE mode = s_axilite port = t_high
#pragma HLS INTERFACE mode = s_axilite port = alpha
#pragma HLS INTERFACE mode = s_axilite port = hot_thresh
#pragma HLS INTERFACE mode = s_axilite port = return

  // Per-frame AGC gain in Q16, so the per-pixel path has no divider.
  uint32_t span = (t_high > t_low) ? static_cast<uint32_t>(t_high - t_low) : 1u;
  uint32_t gain_q16 = (255u << 16) / span;

rows:
  for (uint16_t y = 0; y < height; y++) {
#pragma HLS LOOP_TRIPCOUNT min = 1 max = MAX_H
  cols:
    for (uint16_t x = 0; x < width; x++) {
#pragma HLS LOOP_TRIPCOUNT min = 1 max = MAX_W
#pragma HLS PIPELINE II = 1
      rgb_pkt vp = vis_in.read();
      thm_pkt tp = thm_in.read();

      uint32_t vrgb = static_cast<uint32_t>(vp.data);
      int vr = (vrgb >> 16) & 0xFF;
      int vg = (vrgb >> 8) & 0xFF;
      int vb = vrgb & 0xFF;

      uint32_t raw = static_cast<uint32_t>(tp.data) & 0xFFFF;
      uint32_t rel = raw > t_low ? raw - t_low : 0;
      uint32_t heat32 = (rel * gain_q16) >> 16;
      uint8_t heat = heat32 > 255 ? 255 : static_cast<uint8_t>(heat32);

      uint8_t tr, tg, tb;
      ironbow(heat, tr, tg, tb);

      int a = (heat >= hot_thresh) ? alpha : 0;
      int ia = 255 - a;
      // (x*255 + 127) / 255 approximated by (x + 128 + (x >> 8)) >> 8.
      auto mix = [&](int v, int t) {
        int s = v * ia + t * a;
        return clamp_u8((s + 128 + (s >> 8)) >> 8);
      };

      rgb_pkt op;
      op.data = (static_cast<uint32_t>(mix(vr, tr)) << 16) |
                (static_cast<uint32_t>(mix(vg, tg)) << 8) |
                static_cast<uint32_t>(mix(vb, tb));
      op.keep = 0x7;
      op.strb = 0x7;
      op.user = (x == 0 && y == 0) ? 1 : 0;
      op.last = (x == width - 1) ? 1 : 0;
      out.write(op);
    }
  }
}
```

### `fpga/hls/fusion_tb.cpp` {: .file }

```cpp
// C-simulation testbench: synthetic visible gradient + thermal hot spot.
// Checks stream framing and blend behaviour, writes fused.ppm for inspection.
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "fusion.h"

static int failures = 0;
#define CHECK(cond, ...)                 \
  do {                                   \
    if (!(cond)) {                       \
      std::printf("FAIL: " __VA_ARGS__); \
      std::printf("\n");                 \
      failures++;                        \
    }                                    \
  } while (0)

int main() {
  const uint16_t W = 320, H = 240;
  const uint16_t T_LOW = 7000, T_HIGH = 9000;
  const int CX = 200, CY = 120, R = 30;

  hls::stream<rgb_pkt> vis, out;
  hls::stream<thm_pkt> thm;

  for (int y = 0; y < H; y++) {
    for (int x = 0; x < W; x++) {
      uint8_t g = static_cast<uint8_t>(x * 255 / (W - 1));
      rgb_pkt v;
      v.data = (uint32_t(g) << 16) | (uint32_t(g) << 8) | g;
      v.user = (x == 0 && y == 0);
      v.last = (x == W - 1);
      vis.write(v);

      int dx = x - CX, dy = y - CY;
      bool hot = dx * dx + dy * dy <= R * R;
      thm_pkt t;
      t.data = hot ? 9500 : 7200;  // hot spot saturates the AGC window
      t.user = v.user;
      t.last = v.last;
      thm.write(t);
    }
  }

  // Hot-spot-only overlay: threshold 180, 75 % opacity.
  fusion_top(vis, thm, out, W, H, T_LOW, T_HIGH, 192, 180);

  CHECK(vis.empty() && thm.empty(), "inputs not fully consumed");
  CHECK(out.size() == size_t(W) * H, "output size %zu", out.size());

  std::vector<uint32_t> img(size_t(W) * H);
  for (int y = 0; y < H; y++) {
    for (int x = 0; x < W; x++) {
      rgb_pkt o = out.read();
      CHECK(o.user == (x == 0 && y == 0), "TUSER wrong at %d,%d", x, y);
      CHECK(o.last == (x == W - 1), "TLAST wrong at %d,%d", x, y);
      img[size_t(y) * W + x] = static_cast<uint32_t>(o.data) & 0xFFFFFF;
    }
  }

  // Cold background below threshold must pass the visible pixel through unchanged.
  uint32_t bg = img[10 * W + 10];
  uint8_t g10 = static_cast<uint8_t>(10 * 255 / (W - 1));
  CHECK(bg == ((uint32_t(g10) << 16) | (uint32_t(g10) << 8) | g10),
        "background altered: %06x", bg);

  // Hot-spot centre: heat=255 -> palette white; blended with the visible grey.
  uint32_t c = img[size_t(CY) * W + CX];
  uint8_t gc = static_cast<uint8_t>(CX * 255 / (W - 1));
  int r = (c >> 16) & 0xFF, b = c & 0xFF;
  CHECK(r > gc && r >= 230, "hot spot red not boosted: %06x (vis %u)", c, gc);
  CHECK(b > gc, "hot spot not whitened: %06x", c);

  FILE* f = std::fopen("fused.ppm", "wb");
  if (f) {
    std::fprintf(f, "P6\n%d %d\n255\n", W, H);
    for (uint32_t p : img) {
      unsigned char px[3] = {uint8_t(p >> 16), uint8_t(p >> 8), uint8_t(p)};
      std::fwrite(px, 1, 3, f);
    }
    std::fclose(f);
  }

  if (failures) {
    std::printf("%d check(s) failed\n", failures);
    return EXIT_FAILURE;
  }
  std::printf("PASS: %dx%d fused, centre=%06x, bg=%06x -> fused.ppm\n", W, H, c, bg);
  return EXIT_SUCCESS;
}
```

### `fpga/hls/hls_shim.h` {: .file }

```cpp
// Minimal stand-in for Vitis HLS headers so the kernel can be C-simulated with
// plain g++. Not used during real HLS synthesis (USE_HLS_SHIM is undefined there).
#pragma once
#include <cstdint>
#include <queue>
#include <stdexcept>

namespace hls {
template <typename T>
class stream {
 public:
  void write(const T& v) { q_.push(v); }
  T read() {
    if (q_.empty()) throw std::runtime_error("hls::stream read on empty stream");
    T v = q_.front();
    q_.pop();
    return v;
  }
  bool empty() const { return q_.empty(); }
  size_t size() const { return q_.size(); }

 private:
  std::queue<T> q_;
};
}  // namespace hls

template <int W, int U, int I, int D>
struct ap_axiu {
  uint64_t data = 0;
  uint8_t keep = 0xFF;
  uint8_t strb = 0xFF;
  uint8_t user = 0;
  uint8_t last = 0;
  uint8_t id = 0;
  uint8_t dest = 0;
};
```

### `fpga/hls/Makefile` {: .file }

```makefile
CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wno-unknown-pragmas -Wno-unused-label -DUSE_HLS_SHIM

fusion_csim: fusion.cpp fusion_tb.cpp fusion.h hls_shim.h
	$(CXX) $(CXXFLAGS) -o $@ fusion.cpp fusion_tb.cpp

test: fusion_csim
	./fusion_csim

clean:
	rm -f fusion_csim fused.ppm

.PHONY: test clean
```

### `fpga/hls/run_hls.tcl` {: .file }

```tcl
# Vitis HLS 2023.2+: synthesise fusion_top for Kria K26 at 300 MHz
# (II=1 at 300 MHz handles 4K60 = ~533 Mpix/s only with 2 px/clk; 1080p60 / 4K30 fit as is).
open_project -reset fusion_prj
set_top fusion_top
add_files fusion.cpp
add_files -tb fusion_tb.cpp
open_solution -reset sol1 -flow_target vivado
set_part xck26-sfvc784-2LV-c
create_clock -period 3.33 -name default
csim_design
csynth_design
export_design -format ip_catalog -vendor drone -library video -version 1.0
exit
```

## Air side (Kria K26 / Raspberry Pi 5)

### `kria/stream_tx.sh` {: .file }

```bash
#!/usr/bin/env bash
# Airborne low-latency encoder + RTP sender.
#   Kria K26 (default): fused NV12 from the FPGA video pipeline -> VCU HW encoder.
#   --sw / --test     : software encoder / test source for bench checks on any PC.
set -euo pipefail

CODEC=h265          # h264 | h265
HOST=127.0.0.1      # GCS IP (ignored with --wfb)
PORT=5600
DEVICE=/dev/video0  # V4L2 node of the fusion output (framebuffer write IP)
WIDTH=1920
HEIGHT=1080
FPS=60
BITRATE=8000        # kbps; lowered by the Pi 5 when link quality drops
SLICES=8
LL_MEM=0            # 1 = XLNXLL sub-frame latency mode (needs sync IP in the design)
WFB=0               # 1 = send to local wfb_tx (FEC radio link) instead of direct UDP
SW=0
TEST=0
DRY=0

usage() {
  cat <<EOF
Usage: $0 [options]
  --codec h264|h265   (default $CODEC)
  --host IP --port N  RTP destination (default $HOST:$PORT)
  --device /dev/videoN  fusion output node (default $DEVICE)
  --size WxH --fps N  (default ${WIDTH}x${HEIGHT}@${FPS})
  --bitrate KBPS      (default $BITRATE)
  --slices N          VCU slices per frame (default $SLICES)
  --ll                XLNXLL sub-frame low-latency memory mode
  --wfb               output to wfb_tx on 127.0.0.1:5600
  --sw                software encoder (x264/x265) instead of the VCU
  --test              videotestsrc with clock overlay instead of the camera
  --dry-run           print the pipeline only
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --codec) CODEC="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --size) WIDTH="${2%x*}"; HEIGHT="${2#*x}"; shift 2 ;;
    --fps) FPS="$2"; shift 2 ;;
    --bitrate) BITRATE="$2"; shift 2 ;;
    --slices) SLICES="$2"; shift 2 ;;
    --ll) LL_MEM=1; shift ;;
    --wfb) WFB=1; shift ;;
    --sw) SW=1; shift ;;
    --test) TEST=1; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[[ "$CODEC" == h264 || "$CODEC" == h265 ]] || { echo "codec must be h264 or h265" >&2; exit 2; }
if [[ $WFB -eq 1 ]]; then HOST=127.0.0.1; PORT=5600; fi

MEM=""
[[ $LL_MEM -eq 1 ]] && MEM="(memory:XLNXLL)"

if [[ $TEST -eq 1 ]]; then
  SRC="videotestsrc is-live=true pattern=ball ! video/x-raw,format=NV12,width=$WIDTH,height=$HEIGHT,framerate=$FPS/1 ! clockoverlay time-format=%H:%M:%S halignment=left valignment=top font-desc=\"Sans 36\" ! timeoverlay halignment=right valignment=top font-desc=\"Sans 36\""
else
  SRC="v4l2src device=$DEVICE io-mode=4 do-timestamp=true ! video/x-raw$MEM,format=NV12,width=$WIDTH,height=$HEIGHT,framerate=$FPS/1"
fi

if [[ $SW -eq 1 ]]; then
  # Bench only: x264/x265 zero-latency, intra refresh, no B-frames.
  if [[ $CODEC == h264 ]]; then
    ENC="x264enc tune=zerolatency speed-preset=ultrafast bitrate=$BITRATE key-int-max=$((FPS * 2)) intra-refresh=true bframes=0 sliced-threads=true ! video/x-h264,profile=baseline,stream-format=byte-stream"
  else
    ENC="videoconvert ! video/x-raw,format=I420 ! x265enc tune=zerolatency speed-preset=ultrafast bitrate=$BITRATE key-int-max=$((FPS * 2)) ! video/x-h265,stream-format=byte-stream"
  fi
else
  # Zynq UltraScale+ VCU low-latency settings (PG252 / Xilinx VCU low-latency TRD):
  #  - low-delay-p GOP (no B-frames), CBR low-latency rate control
  #  - GDR intra refresh: no IDR bursts, self-heals after packet loss
  #  - N slices emitted as soon as encoded (alignment=nal)
  ENC="omx${CODEC}enc control-rate=low-latency target-bitrate=$BITRATE gop-mode=low-delay-p gdr-mode=horizontal periodicity-idr=$((FPS * 4)) num-slices=$SLICES prefetch-buffer=true cpb-size=500 initial-delay=250 filler-data=false ! video/x-$CODEC,alignment=nal"
fi

PAY="rtp${CODEC}pay pt=96 mtu=1200 config-interval=1 aggregate-mode=zero-latency"
SINK="udpsink host=$HOST port=$PORT sync=false async=false qos-dscp=46 buffer-size=2097152"

PIPELINE="$SRC ! queue max-size-buffers=1 leaky=downstream ! $ENC ! ${CODEC}parse ! $PAY ! $SINK"

echo "gst-launch-1.0 -e $PIPELINE"
[[ $DRY -eq 1 ]] && exit 0
# shellcheck disable=SC2086
eval exec gst-launch-1.0 -e $PIPELINE
```

### `rpi5/mavlink-router.conf` {: .file }

```ini
# mavlink-router config for the Raspberry Pi 5 / CM5 companion computer.
# Install: https://github.com/mavlink-router/mavlink-router  -> /etc/mavlink-router/main.conf
[General]
TcpServerPort = 5760
ReportStats = false

# Flight controller (PX4 / ArduPilot) on the Pi 5 UART
[UartEndpoint fc]
Device = /dev/ttyAMA0
Baud = 921600

# Telemetry to the GCS over the radio link (WFB-ng tunnel or radio IP)
[UdpEndpoint gcs]
Mode = Normal
Address = 192.168.1.10
Port = 14550

# Local consumers (analytics, link-adaptation controller)
[UdpEndpoint local]
Mode = Server
Address = 127.0.0.1
Port = 14551
```

## Ground Control Station

### `ground/stream_rx.sh` {: .file }

```bash
#!/usr/bin/env bash
# Ground Control Station low-latency RTP receiver + decoder.
# Tees raw RTP to 127.0.0.1:5601 for tools/link_monitor.py.
set -euo pipefail

CODEC=h265
PORT=5600
DECODER=auto      # auto | nv | vaapi | sw
JITTER_MS=10      # 0-20 ms; raise only if the display stutters
MONITOR_PORT=5601
SINK=autovideosink
DRY=0

usage() {
  cat <<EOF
Usage: $0 [--codec h264|h265] [--port N] [--decoder auto|nv|vaapi|sw]
          [--jitter MS] [--monitor-port N|0] [--sink ELEMENT] [--dry-run]
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --codec) CODEC="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --decoder) DECODER="$2"; shift 2 ;;
    --jitter) JITTER_MS="$2"; shift 2 ;;
    --monitor-port) MONITOR_PORT="$2"; shift 2 ;;
    --sink) SINK="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[[ "$CODEC" == h264 || "$CODEC" == h265 ]] || { echo "codec must be h264 or h265" >&2; exit 2; }
ENCNAME=$([[ $CODEC == h264 ]] && echo H264 || echo H265)

has() { gst-inspect-1.0 "$1" >/dev/null 2>&1; }

if [[ $DECODER == auto ]]; then
  if command -v gst-inspect-1.0 >/dev/null && has "nv${CODEC}dec"; then DECODER=nv
  elif command -v gst-inspect-1.0 >/dev/null && has "va${CODEC}dec"; then DECODER=vaapi
  else DECODER=sw; fi
fi

case "$DECODER" in
  nv) DEC="nv${CODEC}dec" ;;
  vaapi) DEC="va${CODEC}dec" ;;
  sw) DEC="avdec_${CODEC} max-threads=1 output-corrupt=true" ;;
  *) echo "bad decoder: $DECODER" >&2; exit 2 ;;
esac

CAPS="application/x-rtp,media=video,clock-rate=90000,encoding-name=$ENCNAME,payload=96"
SRC="udpsrc port=$PORT buffer-size=2097152 caps=\"$CAPS\""
DECODE="rtpjitterbuffer latency=$JITTER_MS drop-on-latency=true ! rtp${CODEC}depay ! ${CODEC}parse ! $DEC ! videoconvert ! fpsdisplaysink video-sink=$SINK sync=false text-overlay=true"

if [[ "$MONITOR_PORT" != 0 ]]; then
  PIPELINE="$SRC ! tee name=t t. ! queue leaky=downstream ! udpsink host=127.0.0.1 port=$MONITOR_PORT sync=false async=false t. ! queue max-size-buffers=0 max-size-time=0 ! $DECODE"
else
  PIPELINE="$SRC ! $DECODE"
fi

echo "gst-launch-1.0 $PIPELINE"
[[ $DRY -eq 1 ]] && exit 0
# shellcheck disable=SC2086
eval exec gst-launch-1.0 $PIPELINE
```

### `tools/link_monitor.py` {: .file }

```python
#!/usr/bin/env python3
"""RTP link monitor: packet loss, reordering, inter-arrival jitter (RFC 3550)
and throughput, printed once per interval.

Intended use: run on the GCS (fed by ground/stream_rx.sh --monitor-port) and
send the JSON summary to the Pi 5, which lowers the VCU bitrate / raises FEC
redundancy when loss or jitter grows (e.g. under multipath fading).
"""
import argparse
import json
import socket
import struct
import sys
import time

RTP_CLOCK = 90000


class RtpStats:
    def __init__(self):
        self.reset_interval()
        self.jitter = 0.0
        self.last_transit = None
        self.highest_seq = None

    def reset_interval(self):
        self.received = 0
        self.expected = 0
        self.reordered = 0
        self.bytes = 0

    def on_packet(self, data: bytes, arrival: float) -> None:
        if len(data) < 12 or (data[0] >> 6) != 2:
            return
        seq, ts = struct.unpack("!HI", data[2:8])
        self.received += 1
        self.bytes += len(data)

        if self.highest_seq is None:
            self.highest_seq = seq
            self.expected += 1
        else:
            delta = (seq - self.highest_seq) & 0xFFFF
            if delta == 0 or delta >= 0x8000:
                self.reordered += 1  # duplicate or late packet
            else:
                self.expected += delta
                self.highest_seq = seq

        transit = arrival * RTP_CLOCK - ts
        if self.last_transit is not None:
            d = abs(transit - self.last_transit)
            # Skip wraps of the 32-bit RTP timestamp.
            if d < RTP_CLOCK * 10:
                self.jitter += (d - self.jitter) / 16.0
        self.last_transit = transit

    def summary(self, interval: float) -> dict:
        lost = max(self.expected - self.received + self.reordered, 0)
        loss = (lost / self.expected * 100.0) if self.expected else 0.0
        return {
            "t": round(time.time(), 3),
            "pkts": self.received,
            "loss_pct": round(loss, 2),
            "reordered": self.reordered,
            "jitter_ms": round(self.jitter / RTP_CLOCK * 1000.0, 3),
            "kbps": round(self.bytes * 8 / interval / 1000.0, 1),
        }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=5601)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--forward", help="host:port to send JSON summaries to (e.g. the Pi 5)")
    ap.add_argument("--count", type=int, default=0, help="stop after N reports (0 = forever)")
    args = ap.parse_args(argv)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.bind, args.port))
    sock.settimeout(0.1)

    fwd = None
    if args.forward:
        host, port = args.forward.rsplit(":", 1)
        fwd = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM), (host, int(port)))

    stats = RtpStats()
    next_report = time.monotonic() + args.interval
    reports = 0
    try:
        while True:
            try:
                data = sock.recv(65535)
                stats.on_packet(data, time.monotonic())
            except socket.timeout:
                pass
            now = time.monotonic()
            if now >= next_report:
                line = json.dumps(stats.summary(args.interval))
                print(line, flush=True)
                if fwd:
                    fwd[0].sendto(line.encode(), fwd[1])
                stats.reset_interval()
                next_report = now + args.interval
                reports += 1
                if args.count and reports >= args.count:
                    return 0
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
```

## Documentation tooling

### `docs/make_figures.py` {: .file }

```python
#!/usr/bin/env python3
"""Generate all report figures (block diagrams + analytical/simulated graphs).

Every graph is produced from an explicit model with stated assumptions so the
figures are reproducible:  python3 make_figures.py  -> figures/*.png
"""
import math
import os
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "figures"
OUT.mkdir(exist_ok=True)

NAVY, BLUE, TEAL, ORANGE, RED, GREY, GREEN = (
    "#1f3b5c", "#2f6fb0", "#1b9e8f", "#e0782b", "#c0392b", "#8a8f98", "#2e8b57")
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.5, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.grid": True, "grid.alpha": 0.3,
    "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 100,
})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(OUT / name, dpi=200, bbox_inches="tight")
    plt.close(fig)


def dot(name, src):
    subprocess.run(["dot", "-Tpng", "-Gdpi=200", "-o", str(OUT / name)],
                   input=src.encode(), check=True)


# --------------------------------------------------------------------------
# Block diagrams (Graphviz)
# --------------------------------------------------------------------------
COMMON = '''
  graph [fontname="DejaVu Sans", fontsize=11, nodesep=0.35, ranksep=0.45, bgcolor=white];
  node  [fontname="DejaVu Sans", fontsize=10, shape=box, style="rounded,filled", fillcolor="#eef3f9", color="#1f3b5c", penwidth=1.2];
  edge  [fontname="DejaVu Sans", fontsize=8.5, color="#1f3b5c", penwidth=1.2];
'''

dot("fig01_system_architecture.png", f'''digraph G {{ {COMMON} rankdir=LR;
  subgraph cluster_air {{ label="AIRBORNE UNIT  (sealed IP67 enclosure, conduction-cooled)"; style="rounded,dashed"; color="#1f3b5c"; fontcolor="#1f3b5c";
    eo  [label="EO camera\\nMIPI CSI-2\\n(AR1335 1080p30 /\\nIMX219 720p60)", fillcolor="#fff4e6"];
    ir  [label="Thermal camera\\nFLIR Boson 640\\n60 Hz (USB 3.0)", fillcolor="#fff4e6"];
    subgraph cluster_k26 {{ label="Kria K26 SOM (XCK26 Zynq UltraScale+ EV)"; style="rounded,filled"; fillcolor="#f6f8fb"; color="#2f6fb0";
      pl  [label="Programmable Logic\\nCSI-2 Rx + ISP | thermal_proc\\nfusion_top (align + blend)\\nDPU B1152 (AI)", fillcolor="#dbe8f6"];
      vcu [label="VCU hard block\\nH.264 / H.265\\nlow-latency, slices, GDR", fillcolor="#d5f0ea"];
      ps  [label="ARM A53 Linux\\nGStreamer RTP + FEC\\n(WFB-ng tx)", fillcolor="#dbe8f6"];
    }}
    rpi [label="Raspberry Pi 5 / CM5\\nMAVLink router\\nlink-adaptation ctrl\\nanalytics", fillcolor="#efe8f7"];
    fc  [label="Flight controller\\nPX4 / ArduPilot", fillcolor="#f2f2f2"];
    radio [label="Radio\\n5.8 GHz, 2x2 MIMO\\nFEC, no ARQ\\ncirc. polarised", fillcolor="#fde2e0"];
  }}
  subgraph cluster_gcs {{ label="GROUND CONTROL STATION"; style="rounded,dashed"; color="#1f3b5c"; fontcolor="#1f3b5c";
    grx [label="Diversity receiver\\n2-4 antennas on mast\\n(MRC / selection)", fillcolor="#fde2e0"];
    dec [label="FEC decode\\njitter buffer 10-30 ms\\nHW decoder (NVDEC/VA-API)", fillcolor="#d5f0ea"];
    mon [label="link_monitor.py\\nloss / jitter / kbps", fillcolor="#efe8f7"];
    ui  [label="QGroundControl /\\noperator display", fillcolor="#f2f2f2"];
  }}
  eo -> pl [label="MIPI"]; ir -> ps [label="USB3 UVC"]; ps -> pl [label="thermal\\nframes (DMA)"];
  pl -> vcu [label="NV12 fused\\n(sub-frame)"]; vcu -> ps [label="NAL slices"]; ps -> radio [label="RTP+FEC"];
  rpi -> ps [label="bitrate / FEC\\nset-points", dir=both, style=dashed]; fc -> rpi [label="MAVLink", dir=both];
  radio -> grx [label="RF link", style=bold, color="#c0392b", fontcolor="#c0392b"];
  grx -> dec -> ui; dec -> mon [style=dashed];
  mon -> rpi [label="link report\\n(uplink, 5 Hz)", style=dashed, constraint=false, color="#6b4fa0", fontcolor="#6b4fa0"];
}}''')

dot("fig02_fpga_datapath.png", f'''digraph G {{ {COMMON} rankdir=LR;
  subgraph cluster_pl {{ label="PROGRAMMABLE LOGIC (modified dualcam_dpu overlay)"; style="rounded"; color="#2f6fb0";
    csi  [label="MIPI CSI-2 Rx\\n(existing)"];
    isp  [label="ISP / AP1302 path\\n(existing)"];
    fbr  [label="Thermal frame reader\\n(AXI-MM -> AXIS)\\nlatest-frame, 60 Hz", fillcolor="#d5f0ea"];
    up   [label="2-tap bilinear upscaler\\n640x512 -> EO size\\n(2 line buffers, LUTRAM)", fillcolor="#d5f0ea"];
    fus  [label="fusion_top (HLS)\\nAGC + ironbow + alpha\\nII=1, 2 px/clk", fillcolor="#d5f0ea"];
    csc  [label="RGB -> NV12\\n(in fusion IP)", fillcolor="#d5f0ea"];
    sync [label="AXI frame-buffer write\\n+ sync IP (XLNXLL)", fillcolor="#d5f0ea"];
    tp   [label="thermal_proc\\n(existing hotspot IP)"];
    dpu  [label="DPU B1152\\n(existing AI)"];
  }}
  subgraph cluster_hard {{ label="HARDENED BLOCKS"; style="rounded"; color="#1b9e8f";
    vcu [label="VCU encoder (hard block)\\nonly a small PL wrapper\\n+ optional URAM enc. buffer", fillcolor="#c9ece4"];
  }}
  ddr [label="DDR4 4 GB\\nCMA 1.5 GB", shape=cylinder, fillcolor="#f2f2f2"];
  csi -> isp; isp -> fus [label="AXIS EO"];
  ddr -> fbr [label="HP port"]; fbr -> up [label="AXIS IR"]; up -> fus;
  fus -> csc; csc -> sync; sync -> ddr [label="HP port"];
  ddr -> vcu [label="slice-sync read"]; vcu -> ddr [label="bitstream"];
  ddr -> tp [dir=both, style=dashed]; ddr -> dpu [dir=both, style=dashed, label="AI frames\\n(decoupled)"];
  legend [shape=note, fillcolor="#ffffff", label="Teal = new IP for this build\\nBlue = reused from tri-modal design\\nAI path is decoupled: video never waits for DPU"];
}}''')

dot("fig03_adaptation_fsm.png", f'''digraph G {{ {COMMON} rankdir=LR;
  node [shape=box, style="rounded,filled"];
  N [label="NOMINAL\\nbitrate 8-12 Mb/s\\nFEC 8/12\\njitter buf 10 ms", fillcolor="#d5f0ea"];
  D [label="DEGRADED\\nbitrate x0.6\\nFEC 8/16\\njitter buf 20 ms", fillcolor="#fff4e6"];
  S [label="SURVIVAL\\n720p30 / thermal-only\\n2-3 Mb/s, FEC 8/20\\nIDR on request", fillcolor="#fde2e0"];
  N -> D [label="loss > 5 %  or\\njitter > 15 ms  or\\nkbps < 0.8 x target (2 s)"];
  D -> S [label="loss > 15 %  or\\nRSSI < sens + 6 dB"];
  S -> D [label="loss < 3 % for 5 s"];
  D -> N [label="loss < 1 % and\\njitter < 5 ms for 5 s"];
  N -> N [label="+5 % bitrate / 2 s\\nwhile headroom"];
}}''')

dot("fig04_threat_mitigation_map.png", f'''digraph G {{ {COMMON} rankdir=LR; ranksep=0.9; nodesep=0.12;
  node [width=2.4];
  subgraph cluster_c {{ label="ENVIRONMENTAL / OPERATIONAL CAUSE"; color="#c0392b"; fontcolor="#c0392b"; style=rounded;
    c1 [label="Multipath / reflections", fillcolor="#fde2e0"]; c2 [label="Fresnel blockage, terrain, foliage", fillcolor="#fde2e0"];
    c3 [label="RF interference / jamming", fillcolor="#fde2e0"]; c4 [label="Antenna nulls (bank/yaw)", fillcolor="#fde2e0"];
    c5 [label="Heat / sun load", fillcolor="#fde2e0"]; c6 [label="Cold / icing", fillcolor="#fde2e0"];
    c7 [label="Rain, dust, humidity", fillcolor="#fde2e0"]; c8 [label="Vibration / shock", fillcolor="#fde2e0"];
    c9 [label="High-entropy scenes\\n(rain, smoke, fast motion)", fillcolor="#fde2e0"]; c10 [label="Range / path loss", fillcolor="#fde2e0"]; }}
  subgraph cluster_e {{ label="EFFECT ON LINK / SYSTEM"; color="#e0782b"; fontcolor="#e0782b"; style=rounded;
    e1 [label="Packet loss bursts", fillcolor="#fff4e6"]; e2 [label="Jitter", fillcolor="#fff4e6"];
    e3 [label="Capacity < bitrate\\n(queue build-up)", fillcolor="#fff4e6"]; e4 [label="Thermal throttling /\\nbrown-out / resets", fillcolor="#fff4e6"]; }}
  subgraph cluster_m {{ label="MITIGATION IN THIS BUILD"; color="#1b9e8f"; fontcolor="#1b9e8f"; style=rounded;
    m1 [label="FEC (WFB-ng), no ARQ", fillcolor="#d5f0ea"]; m2 [label="2x2 MIMO + GCS diversity,\\ncirc. polarisation, mast", fillcolor="#d5f0ea"];
    m3 [label="Slices + GDR intra-refresh", fillcolor="#d5f0ea"]; m4 [label="Adaptive bitrate / FEC FSM", fillcolor="#d5f0ea"];
    m5 [label="Small adaptive jitter buffer", fillcolor="#d5f0ea"]; m6 [label="Industrial K26 / CM5,\\nheater, heat-pipe, conformal coat", fillcolor="#d5f0ea"];
    m7 [label="Shielded USB3, 5.8 GHz,\\nchannel scan", fillcolor="#d5f0ea"]; m8 [label="Locking connectors,\\nisolators, potting", fillcolor="#d5f0ea"]; }}
  c1 -> e1; c1 -> e2; c2 -> e1; c2 -> e3; c3 -> e1; c3 -> e3; c4 -> e1; c10 -> e3; c9 -> e3;
  c5 -> e4; c6 -> e4; c7 -> e4; c8 -> e4; c7 -> e1 [style=dashed];
  e1 -> m1; e1 -> m2; e1 -> m3; e2 -> m5; e3 -> m4; e3 -> m2; e4 -> m6; e4 -> m8; c3 -> m7 [style=dashed, constraint=false];
}}''')

dot("fig05_build_process.png", f'''digraph G {{ {COMMON} rankdir=LR; nodesep=0.25;
  node [width=1.9];
  a [label="1. Baseline\\nmeasure current\\ntri-modal system"];
  b [label="2. HLS IP\\nfusion_top C-sim\\n-> synth -> cosim"];
  c [label="3. Vivado\\nadd VCU + reader +\\nfusion, keep DPU"];
  d [label="4. Timing &\\nutilisation\\nclosure (<80 % LUT)"];
  e [label="5. Overlay\\nbit.bin + dtbo +\\nxclbin (xmutil)"];
  f [label="6. Software\\nGStreamer VCU,\\nWFB-ng, Pi 5 ctrl"];
  g [label="7. Bench V&V\\nlatency, fps,\\nloss injection"];
  h [label="8. Environmental\\nchamber, vibration,\\nEMI"];
  i [label="9. Field trials\\nrange, multipath,\\nweather"];
  a -> b -> c -> d -> e -> f -> g -> h -> i;
  d -> c [label="BRAM/timing fail", style=dashed, color="#c0392b", fontcolor="#c0392b"];
  g -> f [label="tune", style=dashed, color="#c0392b", fontcolor="#c0392b"];
}}''')

dot("fig06_test_setup.png", f'''digraph G {{ {COMMON} rankdir=LR;
  clk [label="Reference display\\nms clock / LED\\n(240 Hz)", fillcolor="#fff4e6"];
  dut [label="Air unit (DUT)\\nEO + thermal +\\nKria + Pi 5", fillcolor="#dbe8f6"];
  att [label="RF path\\nprogrammable attenuator\\n+ channel emulator\\n(fading, loss)", fillcolor="#fde2e0"];
  gcs [label="GCS receiver\\n+ display", fillcolor="#d5f0ea"];
  cam [label="High-speed camera\\n(240-960 fps)\\nsees clock + GCS", fillcolor="#efe8f7"];
  log [label="Logger\\nlink_monitor JSON,\\nfps, temps, RSSI", fillcolor="#f2f2f2"];
  ch  [label="Climatic chamber\\n-30 C ... +55 C", shape=note, fillcolor="#ffffff"];
  clk -> dut [label="optical"]; dut -> att [label="RF coax"]; att -> gcs; gcs -> cam [label="optical"]; clk -> cam [label="optical"];
  gcs -> log; dut -> log [style=dashed]; ch -> dut [style=dotted, arrowhead=none];
}}''')

# --------------------------------------------------------------------------
# Graphs
# --------------------------------------------------------------------------

# Fig 7: latency budget comparison (stacked bars, midpoint of stated ranges)
stages = ["Sensor exposure+readout", "ISP / fusion", "Encode", "Packetise + FEC",
          "Air link (incl. retries)", "GCS buffer + decode", "Display"]
designs = {
    "Current tri-modal\n(MJPEG 640x360, HTTP)": [33, 15, 20, 2, 60, 40, 12],
    "Pi 5 only\n(software x264)": [17, 25, 100, 3, 120, 100, 12],
    "Proposed\n(K26 VCU + FEC)": [17, 0.5, 6, 2, 6, 12, 12],
}
colors = [GREY, BLUE, ORANGE, TEAL, RED, "#6b4fa0", NAVY]
fig, ax = plt.subplots(figsize=(8.5, 3.8))
left = np.zeros(len(designs))
names = list(designs)
for i, s in enumerate(stages):
    vals = np.array([designs[n][i] for n in names])
    ax.barh(names, vals, left=left, color=colors[i], label=s, edgecolor="white")
    left += vals
for y, tot in enumerate(left):
    ax.text(tot + 4, y, f"~{tot:.0f} ms", va="center", fontweight="bold")
ax.set_xlabel("Glass-to-glass latency (ms) - midpoint estimates")
ax.set_title("Latency budget by stage")
ax.set_xlim(0, max(left) * 1.18)
ax.invert_yaxis()
ax.legend(ncol=4, fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.2), frameon=False)
save(fig, "fig07_latency_budget.png")

# Fig 8: FPGA utilisation current vs projected
res = ["LUT", "FF", "BRAM", "URAM", "DSP"]
total = np.array([117120, 234240, 144, 64, 1248])
used = np.array([64890, 91039, 117.5, 40, 290])
add_lo = np.array([10000, 12000, 3, 4, 15])
add_hi = np.array([17000, 24000, 11, 8, 30])
cur = used / total * 100
proj_mid = (used + (add_lo + add_hi) / 2) / total * 100
err = (add_hi - add_lo) / 2 / total * 100
x = np.arange(len(res))
fig, ax = plt.subplots(figsize=(7.5, 3.6))
ax.bar(x - 0.18, cur, 0.36, color=BLUE, label="Current (dualcam_dpu_v30)")
ax.bar(x + 0.18, proj_mid, 0.36, color=ORANGE, yerr=err, capsize=4, label="Projected (+VCU, reader, fusion)")
ax.axhline(80, color=RED, ls="--", lw=1)
ax.text(4.45, 81.5, "80 % routing guideline", color=RED, ha="right", fontsize=8)
for i in range(len(res)):
    ax.text(x[i] - 0.18, cur[i] + 1.5, f"{cur[i]:.0f}%", ha="center", fontsize=8)
    ax.text(x[i] + 0.18, proj_mid[i] + err[i] + 1.5, f"{proj_mid[i]:.0f}%", ha="center", fontsize=8)
ax.set_xticks(x, res)
ax.set_ylabel("Utilisation of XCK26 (%)")
ax.set_ylim(0, 105)
ax.set_title("PL resource utilisation: current vs projected")
ax.legend(loc="upper left", fontsize=8)
save(fig, "fig08_fpga_utilisation.png")

# Fig 9: link budget vs distance (5.8 GHz)
f_hz = 5.8e9
d = np.logspace(np.log10(50), np.log10(10000), 400)
fspl = 20 * np.log10(d) + 20 * np.log10(f_hz) - 147.55
eirp, g_rx, losses = 23 + 3, 10, 3          # dBm, dBi, dB (cables/connectors/body)
pr = eirp + g_rx - losses - fspl
fig, ax = plt.subplots(figsize=(7.5, 3.8))
ax.semilogx(d, pr, color=NAVY, lw=2, label="Received power (free space)")
ax.fill_between(d, pr - 20, pr, color=RED, alpha=0.08, label="Multipath fade envelope (up to 20 dB)")
for sens, lab, c in [(-89, "MCS1 QPSK-1/2 (~13 Mb/s PHY)", TEAL), (-84, "MCS3 16QAM-1/2 (~26 Mb/s)", ORANGE), (-77, "MCS5 64QAM-2/3 (~52 Mb/s)", RED)]:
    ax.axhline(sens, color=c, ls="--", lw=1)
    ax.text(55, sens + 0.8, f"{lab}: {sens} dBm", color=c, fontsize=7.5)
    d10 = 10 ** ((eirp + g_rx - losses - (sens + 10) + 147.55 - 20 * np.log10(f_hz)) / 20)
    ax.plot(d10, sens + 10, "o", color=c)
ax.set_xlabel("Distance (m)")
ax.set_ylabel("Received power (dBm)")
ax.set_title("5.8 GHz link budget  (EIRP 26 dBm, GCS 10 dBi, 3 dB losses)")
ax.set_ylim(-100, -30)
ax.legend(loc="upper right", fontsize=8)
ax.text(60, -97, "Dots: range where 10 dB fade margin remains", fontsize=7.5, color=GREY)
save(fig, "fig09_link_budget.png")

# Fig 10: two-ray multipath model
lam = 3e8 / f_hz
def two_ray(d, ht, hr, gamma):
    r_los = np.sqrt(d ** 2 + (ht - hr) ** 2)
    r_ref = np.sqrt(d ** 2 + (ht + hr) ** 2)
    phase = 2 * np.pi * (r_ref - r_los) / lam
    field = 1 + gamma * (r_los / r_ref) * np.exp(-1j * phase)
    return eirp + g_rx - losses - (20 * np.log10(4 * np.pi * r_los / lam)) + 20 * np.log10(np.abs(field))
dd = np.linspace(100, 3000, 6000)
fig, ax = plt.subplots(figsize=(7.5, 3.8))
ax.plot(dd, two_ray(dd, 30, 1.5, -0.95), color=RED, lw=0.8, alpha=0.85, label="Over water, GCS antenna 1.5 m (Γ≈-0.95)")
ax.plot(dd, two_ray(dd, 30, 1.5, -0.4), color=ORANGE, lw=0.8, alpha=0.9, label="Over dry ground, 1.5 m (Γ≈-0.4)")
ax.plot(dd, eirp + g_rx - losses - (20 * np.log10(4 * np.pi * dd / lam)), color=NAVY, lw=2, label="Free space (no reflection)")
ax.axhline(-79, color=TEAL, ls="--", lw=1)
ax.text(2950, -77.5, "MCS1 sensitivity + 10 dB", ha="right", color=TEAL, fontsize=8)
ax.set_xlabel("Horizontal distance (m)  -  drone altitude 30 m")
ax.set_ylabel("Received power (dBm)")
ax.set_title("Two-ray ground-reflection model: multipath nulls")
ax.set_ylim(-110, -40)
ax.legend(fontsize=7.5, loc="lower left")
save(fig, "fig10_two_ray_multipath.png")

# Fig 11: Fresnel zone radius at midpoint
D = np.linspace(0.1, 10, 300)
fig, ax = plt.subplots(figsize=(7.0, 3.4))
for f, c in [(2.4, ORANGE), (5.8, BLUE)]:
    r = 8.657 * np.sqrt(D / f)
    ax.plot(D, r, color=c, lw=2, label=f"{f} GHz first Fresnel radius")
    ax.plot(D, 0.6 * r, color=c, lw=1, ls="--", label=f"{f} GHz 60 % clearance")
ax.set_xlabel("Link distance (km)")
ax.set_ylabel("Radius at midpoint (m)")
ax.set_title("Required clearance above terrain / obstacles")
ax.legend(fontsize=8)
save(fig, "fig11_fresnel.png")

# Fig 12: Rayleigh fading outage vs fade margin with diversity
M = np.linspace(0, 30, 300)
xm = 10 ** (-M / 10)
fig, ax = plt.subplots(figsize=(7.0, 3.6))
for L, c in [(1, RED), (2, ORANGE), (4, TEAL)]:
    p = 1 - np.exp(-xm) * sum(xm ** k / math.factorial(k) for k in range(L))
    ax.semilogy(M, p, color=c, lw=2, label=f"{L}-branch MRC" if L > 1 else "Single antenna")
ax.semilogy(M, (1 - np.exp(-xm)) ** 2, color=ORANGE, ls=":", lw=1.5, label="2-branch selection")
ax.axhline(1e-3, color=GREY, ls="--", lw=1)
ax.text(29.5, 1.3e-3, "0.1 % outage target", ha="right", color=GREY, fontsize=8)
ax.set_ylim(1e-6, 1)
ax.set_xlabel("Fade margin (dB)")
ax.set_ylabel("Outage probability")
ax.set_title("Rayleigh-fading outage: benefit of receive diversity")
ax.legend(fontsize=8)
save(fig, "fig12_diversity_outage.png")

# Fig 13: frame error rate vs packet loss with FEC
def binom_tail(n, k, p):
    """P(more than n-k losses among n)."""
    return sum(math.comb(n, j) * p ** j * (1 - p) ** (n - j) for j in range(n - k + 1, n + 1))
ploss = np.linspace(0.0005, 0.35, 300)
pkts_per_frame = int(8e6 / 60 / 8 / 1200) + 1   # 8 Mb/s, 60 fps, 1200 B packets
blocks = math.ceil(pkts_per_frame / 8)
fig, ax = plt.subplots(figsize=(7.0, 3.6))
ax.semilogy(ploss * 100, 1 - (1 - ploss) ** pkts_per_frame, color=RED, lw=2, label=f"No FEC ({pkts_per_frame} pkts/frame)")
for n, c in [(12, ORANGE), (16, TEAL), (20, BLUE)]:
    pb = np.array([binom_tail(n, 8, p) for p in ploss])
    ax.semilogy(ploss * 100, 1 - (1 - pb) ** blocks, color=c, lw=2, label=f"FEC k/n = 8/{n}")
ax.axhline(0.01, color=GREY, ls="--", lw=1)
ax.text(34, 0.013, "1 % corrupted frames", ha="right", color=GREY, fontsize=8)
ax.set_ylim(1e-7, 1.5)
ax.set_xlabel("Random packet loss on air (%)")
ax.set_ylabel("Frame error probability")
ax.set_title("Frame errors vs packet loss (8 Mb/s, 1080p60, i.i.d. loss)")
ax.legend(fontsize=8, loc="lower right")
save(fig, "fig13_fec_frame_error.png")

# Fig 14: ARQ vs FEC latency vs loss
pl = np.linspace(0, 0.3, 200)
rtt, slot = 4.0, 1.2
arq_mean = 3 + slot + rtt * pl / (1 - pl)
arq_p99 = 3 + slot + rtt * np.ceil(np.log(0.01) / np.log(np.maximum(pl, 1e-9)) - 1).clip(0, 7)
fec_lat = np.full_like(pl, 3 + slot + 1.3)
fig, ax = plt.subplots(figsize=(7.0, 3.4))
ax.plot(pl * 100, arq_mean, color=ORANGE, lw=2, label="ARQ (Wi-Fi retries) - mean")
ax.step(pl * 100, arq_p99, color=RED, lw=2, where="post", label="ARQ - 99th percentile")
ax.plot(pl * 100, fec_lat, color=TEAL, lw=2, label="FEC 8/12 - constant")
ax.set_xlabel("Packet loss on air (%)")
ax.set_ylabel("Per-packet air latency (ms)")
ax.set_title("Why FEC beats retransmission for live video")
ax.legend(fontsize=8)
save(fig, "fig14_arq_vs_fec.png")

# Fig 15: adaptive bitrate simulation
rng = np.random.default_rng(7)
fps, T = 60, 180
t = np.arange(0, T, 1 / fps)
cap = 22 - 6 * t / T + rng.normal(0, 1.0, t.size).cumsum() * 0.02
cap = np.convolve(np.pad(cap, 15, mode="edge"), np.ones(30) / 30, mode="same")[15:-15]
fade = (t > 55) & (t < 72)
interf = (t > 118) & (t < 131)
cap[fade] *= 0.22
cap[interf] *= 0.35
cap = np.clip(cap, 1.5, None)
loss = np.where(fade, 0.18, np.where(interf, 0.10, 0.008))

def run(adaptive):
    q, rate, est = 0.0, 10.0, cap[0]
    n_fec = 12
    lat, delivered, rates = [], [], []
    for i in range(t.size):
        est += (cap[max(i - 12, 0)] - est) * 0.15            # 200 ms-lagged estimate
        lmeas = loss[max(i - 12, 0)]
        if adaptive:
            n_fec = 12 if lmeas < 0.05 else (16 if lmeas < 0.15 else 20)
            target = np.clip(0.7 * est * 8 / n_fec, 1.5, 12.0)   # budget includes FEC overhead
            rate = target if target < rate else min(rate * 1.0008, target)
        on_air = rate * n_fec / 8 * (1.0 if adaptive else 1.0)
        q = max(0.0, q + (on_air - cap[i]) / fps)               # Mbit in radio queue
        qmax = 0.05 * cap[i] if adaptive else 4.0               # short 50 ms TX queue vs deep default Wi-Fi queue
        overflow = q > qmax
        q = min(q, qmax)
        delay = 17 + 6 + 12 + 12 + q / cap[i] * 1000
        pkts = int(rate * 1e6 / fps / 8 / 1200) + 1
        blocks = math.ceil(pkts / 8)
        pb = binom_tail(n_fec, 8, loss[i])
        ok = (rng.random() > 1 - (1 - pb) ** blocks) and delay < 250 and not overflow
        lat.append(delay)
        delivered.append(ok)
        rates.append(on_air)
    d = np.array(delivered, float)
    fps_series = np.convolve(np.pad(d, fps // 2, mode="edge"), np.ones(fps), mode="same")[fps // 2:-(fps // 2)]
    return np.array(rates), np.array(lat), fps_series

r_fix, l_fix, f_fix = run(False)
r_ad, l_ad, f_ad = run(True)
fig, axs = plt.subplots(3, 1, figsize=(8.0, 7.0), sharex=True)
for a in axs:
    a.axvspan(55, 72, color=RED, alpha=0.08)
    a.axvspan(118, 131, color=ORANGE, alpha=0.1)
axs[0].plot(t, cap, color=NAVY, lw=1.5, label="Link capacity")
axs[0].plot(t, r_fix, color=RED, lw=1.2, label="Fixed: on-air rate (10 Mb/s video, FEC 8/12)")
axs[0].plot(t, r_ad, color=TEAL, lw=1.2, label="Adaptive + 50 ms TX queue: on-air rate")
axs[0].set_ylabel("Mb/s")
axs[0].set_title("Simulated 180 s flight: multipath fade (55-72 s) and interference (118-131 s)")
axs[0].legend(fontsize=7.5, loc="upper right")
axs[1].semilogy(t, l_fix, color=RED, lw=1, label="Fixed bitrate")
axs[1].semilogy(t, l_ad, color=TEAL, lw=1, label="Adaptive")
axs[1].set_ylabel("Glass-to-glass (ms)")
axs[1].legend(fontsize=7.5, loc="upper left")
axs[2].plot(t, f_fix, color=RED, lw=1, label=f"Fixed: {f_fix.mean():.1f} fps avg")
axs[2].plot(t, f_ad, color=TEAL, lw=1, label=f"Adaptive: {f_ad.mean():.1f} fps avg")
axs[2].set_ylabel("Good frames / s")
axs[2].set_xlabel("Time (s)")
axs[2].set_ylim(0, 65)
axs[2].legend(fontsize=7.5, loc="lower left")
save(fig, "fig15_adaptive_sim.png")
SIM = {"fix_fps": f_fix.mean(), "ad_fps": f_ad.mean(),
       "fix_p95": np.percentile(l_fix, 95), "ad_p95": np.percentile(l_ad, 95),
       "fix_fade_fps": f_fix[fade].mean(), "ad_fade_fps": f_ad[fade].mean()}

# Fig 16: latency CDF Monte Carlo
N = 20000
def mc(parts):
    return sum(parts)
cur_l = mc([rng.uniform(17, 33, N), rng.normal(15, 4, N).clip(5), rng.normal(20, 5, N).clip(8),
            rng.exponential(45, N) + 15, rng.normal(40, 12, N).clip(15), rng.uniform(0, 16.7, N)])
pi_l = mc([rng.uniform(8, 17, N), rng.normal(25, 6, N).clip(10), rng.normal(100, 25, N).clip(50),
           rng.exponential(90, N) + 10, rng.normal(100, 30, N).clip(40), rng.uniform(0, 16.7, N)])
pr_l = mc([rng.uniform(8, 17, N), rng.normal(6, 1, N).clip(3), rng.normal(3, 0.5, N).clip(1.5),
           rng.exponential(2, N) + 3, rng.normal(12, 3, N).clip(6), rng.uniform(0, 16.7, N)])
fig, ax = plt.subplots(figsize=(7.0, 3.6))
for arr, lab, c in [(pr_l, "Proposed (K26 VCU + FEC)", TEAL), (cur_l, "Current tri-modal MJPEG", ORANGE), (pi_l, "Pi 5 software encode", RED)]:
    s = np.sort(arr)
    ax.plot(s, np.linspace(0, 1, s.size), color=c, lw=2, label=f"{lab}: p50 {np.median(arr):.0f} / p95 {np.percentile(arr, 95):.0f} ms")
ax.set_xscale("log")
ax.set_xlabel("Glass-to-glass latency (ms, log)")
ax.set_ylabel("Cumulative probability")
ax.set_title("Projected latency distribution (Monte Carlo, 20 000 frames)")
ax.legend(fontsize=7.5, loc="lower right")
save(fig, "fig16_latency_cdf.png")
MC = {k: (np.median(v), np.percentile(v, 95)) for k, v in [("cur", cur_l), ("pi", pi_l), ("pr", pr_l)]}

# Fig 17: frame rate & resolution comparison
fig, ax = plt.subplots(figsize=(7.5, 3.4))
labels = ["Current web\nstream", "Proposed EO\n(AR1335)", "Proposed EO\n(IMX219 720p)", "Proposed\nthermal"]
fpsv = [25, 30, 60, 60]
pix = [640 * 360, 1920 * 1080, 1280 * 720, 640 * 512]
bars = ax.bar(labels, fpsv, color=[GREY, BLUE, BLUE, ORANGE])
for b, p, fv in zip(bars, pix, fpsv):
    ax.text(b.get_x() + b.get_width() / 2, fv + 1.5, f"{fv} fps\n{p/1e6:.2f} MP\n{p*fv/1e6:.0f} MP/s", ha="center", fontsize=8)
ax.set_ylim(0, 85)
ax.set_ylabel("Frames per second at GCS")
ax.set_title("Delivered frame rate and pixel throughput")
save(fig, "fig17_framerate.png")

# Fig 18: bitrate required by codec
res_l = ["640x360@30", "1280x720@60", "1920x1080@30", "1920x1080@60"]
pxs = np.array([640 * 360 * 30, 1280 * 720 * 60, 1920 * 1080 * 30, 1920 * 1080 * 60])
bpp = {"MJPEG (~1.0 bpp)": 1.0, "H.264 low-latency (~0.07 bpp)": 0.07, "H.265 low-latency (~0.045 bpp)": 0.045}
fig, ax = plt.subplots(figsize=(7.5, 3.4))
w = 0.26
for i, (k, v) in enumerate(bpp.items()):
    vals = pxs * v / 1e6
    ax.bar(np.arange(4) + (i - 1) * w, vals, w, label=k, color=[RED, BLUE, TEAL][i])
ax.set_yscale("log")
ax.set_xticks(np.arange(4), res_l)
ax.set_ylabel("Bitrate (Mb/s, log)")
ax.axhline(13, color=GREY, ls="--", lw=1)
ax.text(3.45, 14.5, "MCS1 PHY rate ~13 Mb/s", ha="right", color=GREY, fontsize=8)
ax.set_title("Approximate bitrate needed (moderate-motion aerial scene)")
ax.legend(fontsize=8)
save(fig, "fig18_bitrate_codec.png")

# Fig 19: temperature operating ranges
items = [("K26 SOM C-grade (KV260 kit)", 0, 85, RED), ("K26 SOM I-grade", -40, 100, TEAL),
         ("Raspberry Pi 5 board (ambient)", 0, 50, RED), ("Raspberry Pi CM5 (ambient)", -20, 85, ORANGE),
         ("FLIR Boson 640", -40, 80, TEAL), ("LiPo discharge (typ.)", -20, 60, ORANGE),
         ("Mission envelope (target)", -30, 55, NAVY)]
fig, ax = plt.subplots(figsize=(7.5, 3.4))
for i, (n, lo, hi, c) in enumerate(items):
    ax.barh(i, hi - lo, left=lo, color=c, alpha=0.8 if n.startswith("Mission") else 0.6)
    ax.text(hi + 1.5, i, f"{lo}..{hi} °C", va="center", fontsize=8)
ax.axvspan(-30, 55, color=NAVY, alpha=0.06)
ax.set_yticks(range(len(items)), [i[0] for i in items])
ax.invert_yaxis()
ax.set_xlim(-50, 120)
ax.set_xlabel("Temperature (°C)  -  K26 values are junction (Tj); verify all against current datasheets")
ax.set_title("Operating temperature ranges vs mission envelope")
save(fig, "fig19_temperature.png")

# Fig 20: Gantt
tasks = [("Baseline measurements", 0, 1), ("HLS fusion IP + cosim", 1, 3), ("Vivado integration (VCU, reader)", 2, 4),
         ("Timing / BRAM closure", 5, 2), ("Overlay + PetaLinux/Ubuntu image", 6, 1), ("GStreamer VCU + WFB-ng", 5, 3),
         ("Pi 5 link-adaptation controller", 6, 3), ("Bench V&V (latency, loss injection)", 8, 2),
         ("Enclosure, thermal design", 4, 5), ("Environmental tests", 10, 2), ("Field trials + tuning", 12, 3)]
fig, ax = plt.subplots(figsize=(8.0, 3.8))
for i, (n, s, du) in enumerate(tasks):
    ax.barh(i, du, left=s, color=[BLUE, TEAL, TEAL, ORANGE, BLUE, TEAL, "#6b4fa0", NAVY, GREY, RED, GREEN][i])
ax.set_yticks(range(len(tasks)), [x[0] for x in tasks])
ax.invert_yaxis()
ax.set_xlabel("Week")
ax.set_xticks(range(0, 16))
ax.set_title("Indicative development plan (~15 weeks, 1-2 engineers)")
save(fig, "fig20_gantt.png")

# Fig 21: risk matrix
risks = [("R1 BRAM shortfall", 3, 3), ("R2 HP-port bandwidth", 2, 4), ("R3 KV260 C-grade temp", 4, 4),
         ("R4 Multipath over water", 4, 3), ("R5 USB3 2.4 GHz EMI", 3, 2), ("R6 Boson ITAR/EAR", 3, 4),
         ("R7 RF power regulation", 3, 3), ("R8 Link security", 2, 4), ("R9 Cold battery sag", 3, 4)]
fig, ax = plt.subplots(figsize=(4.8, 4.2))
grid = np.add.outer(np.arange(1, 6), np.arange(1, 6))
ax.imshow(grid, origin="lower", cmap="RdYlGn_r", alpha=0.55, extent=(0.5, 5.5, 0.5, 5.5))
cells = {}
for n, li, im in risks:
    cells.setdefault((li, im), []).append(n.split()[0])
for (li, im), ids in cells.items():
    ax.text(im, li, "\n".join(ids), ha="center", va="center", fontsize=10, fontweight="bold")
ax.set_xlabel("Impact (1-5)")
ax.set_ylabel("Likelihood before mitigation (1-5)")
ax.set_xticks(range(1, 6))
ax.set_yticks(range(1, 6))
ax.grid(False)
ax.set_title("Risk matrix (pre-mitigation)")
save(fig, "fig21_risk_matrix.png")

# Fig 22: measured fusion C-sim output
ppm = HERE.parent / "fpga" / "hls" / "fused.ppm"
if ppm.exists():
    raw = ppm.read_bytes()
    parts = raw.split(b"\n", 3)
    w_, h_ = map(int, parts[1].split())
    img = np.frombuffer(parts[3], np.uint8).reshape(h_, w_, 3)
    fig, ax = plt.subplots(figsize=(5.0, 3.9))
    ax.imshow(img)
    ax.set_title("fusion_top C-simulation output (measured)")
    ax.set_xlabel("Visible grey ramp + thermal hot spot blended at alpha=192, threshold=180")
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    save(fig, "fig22_fusion_csim.png")

with open(OUT / "model_results.txt", "w") as fh:
    fh.write(f"pkts_per_frame={pkts_per_frame} blocks={blocks}\n")
    for k, v in SIM.items():
        fh.write(f"sim_{k}={v:.2f}\n")
    for k, (a, b) in MC.items():
        fh.write(f"mc_{k}_p50={a:.1f} mc_{k}_p95={b:.1f}\n")
print(open(OUT / "model_results.txt").read())
print("figures:", len(os.listdir(OUT)))
```

### `docs/build_report.py` {: .file }

```python
#!/usr/bin/env python3
"""Build report.pdf (WeasyPrint) and report.docx (pandoc) from report.md."""
import re
import subprocess
from datetime import date
from pathlib import Path

import markdown
from weasyprint import HTML

HERE = Path(__file__).resolve().parent
TITLE = "Low-Latency Fused EO/Thermal Video Downlink"
SUBTITLE = "Kria K26 (KV260) + Raspberry Pi 5 — Design, Environmental Analysis, Build Process and Expected Results"
VERSION = "1.0 (Draft for review)"
DATE = date(2026, 12, 8).strftime("%d %B %Y")

CSS = """
@page { size: A4; margin: 20mm 17mm 20mm 17mm;
  @bottom-left { content: "%(title)s  |  v%(version)s"; font-size: 7.5pt; color: #8a8f98; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 7.5pt; color: #8a8f98; } }
@page cover { margin: 0; @bottom-left { content: none; } @bottom-right { content: none; } }
body { font-family: "DejaVu Sans", sans-serif; font-size: 9.3pt; line-height: 1.45; color: #1d2733; }
.cover { page: cover; height: 297mm; background: linear-gradient(160deg, #1f3b5c 0%%, #2f6fb0 70%%, #1b9e8f 100%%);
  color: white; padding: 55mm 20mm 0 20mm; box-sizing: border-box; page-break-after: always; }
.cover .tag { letter-spacing: 3px; font-size: 9pt; opacity: .85; text-transform: uppercase; }
.cover h1 { font-size: 27pt; line-height: 1.15; margin: 8mm 0 5mm 0; border: none; color: white; page-break-before: avoid; }
.cover .sub { font-size: 12.5pt; opacity: .95; max-width: 150mm; }
.cover table { margin-top: 45mm; color: white; border: none; width: 120mm; }
.cover td { border: none; border-bottom: 1px solid rgba(255,255,255,.3); padding: 2.2mm 0; background: none !important; }
.cover td:first-child { opacity: .75; width: 40mm; }
.toc { page-break-after: always; }
.toc h2 { border: none; }
.toc ul { list-style: none; padding-left: 0; } .toc ul ul { padding-left: 6mm; }
.toc li { margin: 1.2mm 0; } .toc a { color: #1d2733; text-decoration: none; }
.toc > ul > li > a { font-weight: bold; }
.toc a::after { content: leader('.') target-counter(attr(href), page); color: #8a8f98; }
h1 { font-size: 16pt; color: #1f3b5c; border-bottom: 2px solid #1b9e8f; padding-bottom: 2mm; margin-top: 0; page-break-before: always; }
h2 { font-size: 12pt; color: #2f6fb0; margin-top: 6mm; page-break-after: avoid; }
h3 { font-size: 10.5pt; color: #1f3b5c; page-break-after: avoid; }
p, li { text-align: justify; }
table { border-collapse: collapse; width: 100%%; margin: 3mm 0 4mm 0; font-size: 8.2pt; page-break-inside: auto; }
th { background: #1f3b5c; color: white; text-align: left; padding: 1.6mm 2mm; }
td { border-bottom: 1px solid #dde3ea; padding: 1.4mm 2mm; vertical-align: top; }
tr:nth-child(even) td { background: #f5f8fb; }
tr { page-break-inside: avoid; }
figure { margin: 4mm 0 5mm 0; text-align: center; page-break-inside: avoid; }
figure img { max-width: 100%%; max-height: 120mm; }
figcaption { font-size: 8pt; color: #5a6573; font-style: italic; margin-top: 1.5mm; }
blockquote { border-left: 4px solid #e0782b; background: #fff6ee; margin: 4mm 0; padding: 2mm 4mm; }
pre { background: #f4f6f9; border: 1px solid #dde3ea; border-left: 3px solid #2f6fb0; padding: 2mm 3mm; font-size: 6.8pt; line-height: 1.3; white-space: pre-wrap; word-wrap: break-word; }
pre code { background: none; padding: 0; font-size: 6.8pt; }
h3.file { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; color: #1b9e8f; margin-top: 5mm; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; background: #eef2f6; padding: 0 1mm; border-radius: 2px; }
hr { display: none; }
"""


def md_to_html(md_text):
    md = markdown.Markdown(extensions=["tables", "toc", "sane_lists", "fenced_code", "attr_list"],
                           extension_configs={"toc": {"toc_depth": "1-2"}})
    body = md.convert(md_text)
    body = re.sub(r'<p><img alt="([^"]*)" src="([^"]*)"\s*/?></p>',
                  r'<figure><img src="\2" alt="\1"/><figcaption>\1</figcaption></figure>', body)
    return body, md.toc


ROOT = HERE.parent
LISTINGS = [
    ("HLS fusion kernel", ["fpga/hls/fusion.h", "fpga/hls/fusion.cpp", "fpga/hls/fusion_tb.cpp",
                           "fpga/hls/hls_shim.h", "fpga/hls/Makefile", "fpga/hls/run_hls.tcl"]),
    ("Air side (Kria K26 / Raspberry Pi 5)", ["kria/stream_tx.sh", "rpi5/mavlink-router.conf"]),
    ("Ground Control Station", ["ground/stream_rx.sh", "tools/link_monitor.py"]),
    ("Documentation tooling", ["docs/make_figures.py", "docs/build_report.py"]),
]
LANG = {".h": "cpp", ".cpp": "cpp", ".sh": "bash", ".py": "python", ".tcl": "tcl", ".conf": "ini"}


def appendices():
    out = ["\n\n# Appendix D – Raw Model Outputs\n",
           "Verbatim output of `docs/make_figures.py` (file `docs/figures/model_results.txt`). "
           "All values are *projected* from the models in Appendix A unless stated as measured in §11.1.\n",
           "```text\n" + (HERE / "figures/model_results.txt").read_text() + "\n```\n"]
    readme = (ROOT / "README.md").read_text()
    readme = re.sub(r"^(#+)", lambda m: "##" + m.group(1)[1:] if len(m.group(1)) == 1 else "###", readme, flags=re.M)
    out += ["\n# Appendix E – Repository README and Quick Start\n", readme, "\n"]
    out += ["\n# Appendix F – Prototype Source Code Listings\n",
            "Complete source of the prototype referenced in §5–§10. Verified on the bench: HLS C-simulation "
            "passes (`make -C fpga/hls test`), shell scripts are shellcheck-clean, and the software-encode loopback "
            "(`stream_tx.sh --sw --test` → `stream_rx.sh`) decodes H.264/H.265 end to end.\n"]
    for group, files in LISTINGS:
        out.append(f"\n## {group}\n")
        for f in files:
            lang = LANG.get(Path(f).suffix, "makefile" if f.endswith("Makefile") else "text")
            out.append(f"\n### `{f}` {{: .file }}\n\n```{lang}\n{(ROOT / f).read_text().rstrip()}\n```\n")
    return "".join(out)


def main():
    src = (HERE / "report.md").read_text(encoding="utf-8") + appendices()
    (HERE / "report_full.md").write_text(src, encoding="utf-8")
    body, toc = md_to_html(src)
    cover = f"""<div class="cover"><div class="tag">Technical Design Report</div><h1 id="cover">{TITLE}</h1>
<div class="sub">{SUBTITLE}</div><table>
<tr><td>Document</td><td>TDR-EOIR-LINK-001</td></tr><tr><td>Version</td><td>{VERSION}</td></tr>
<tr><td>Date</td><td>{DATE}</td></tr><tr><td>Platform</td><td>AMD Kria K26 SOM / KV260, Raspberry Pi 5 / CM5</td></tr>
<tr><td>Classification</td><td>Internal — Engineering</td></tr></table></div>"""
    toc_html = f'<div class="toc"><h2>Contents</h2>{toc}</div>'
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>{TITLE}</title>
<style>{CSS % {"title": TITLE, "version": VERSION}}</style></head><body>{cover}{toc_html}{body}</body></html>"""
    (HERE / "report.html").write_text(html, encoding="utf-8")
    HTML(string=html, base_url=str(HERE)).write_pdf(HERE / "report.pdf")

    subprocess.run(["pandoc", "report_full.md", "-o", "report.docx", "--toc", "--toc-depth=2",
                    "--resource-path", str(HERE),
                    "-M", f"title={TITLE}", "-M", f"subtitle={SUBTITLE}",
                    "-M", f"date={DATE}", "-M", f"author=Version {VERSION}"],
                   cwd=HERE, check=True)
    print("built report.pdf, report.docx, report.html")


if __name__ == "__main__":
    main()
```
