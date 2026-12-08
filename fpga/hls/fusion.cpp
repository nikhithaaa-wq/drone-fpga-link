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
