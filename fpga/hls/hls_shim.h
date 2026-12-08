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
