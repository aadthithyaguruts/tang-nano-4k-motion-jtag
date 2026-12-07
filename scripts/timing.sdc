create_clock -name clk -period 37.037 -waveform {0 18.518} [get_ports {clk}]
create_clock -name jtag_tck -period 100.000 -waveform {0 50.000} [get_pins {u_jtag/tck_o}]
set_clock_groups -asynchronous -group [get_clocks {clk}] -group [get_clocks {jtag_tck}]
