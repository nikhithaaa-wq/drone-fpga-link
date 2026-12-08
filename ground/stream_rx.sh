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
