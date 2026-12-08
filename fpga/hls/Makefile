CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wno-unknown-pragmas -Wno-unused-label -DUSE_HLS_SHIM

fusion_csim: fusion.cpp fusion_tb.cpp fusion.h hls_shim.h
	$(CXX) $(CXXFLAGS) -o $@ fusion.cpp fusion_tb.cpp

test: fusion_csim
	./fusion_csim

clean:
	rm -f fusion_csim fused.ppm

.PHONY: test clean
