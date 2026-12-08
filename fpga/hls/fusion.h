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
