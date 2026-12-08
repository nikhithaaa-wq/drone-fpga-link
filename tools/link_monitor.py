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
