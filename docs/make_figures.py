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
