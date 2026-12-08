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
