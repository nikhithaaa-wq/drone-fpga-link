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
