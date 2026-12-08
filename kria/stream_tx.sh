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
