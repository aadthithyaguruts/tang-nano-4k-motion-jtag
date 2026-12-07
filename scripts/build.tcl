create_project -name motion_jtag -dir /home/aadthithya-guru/fpga_projects/tang-nano-4k-motion-jtag -pn GW1NSR-LV4CQN48PC6/I5 -device_version NA -force
add_file /home/aadthithya-guru/fpga_projects/tang-nano-4k-motion-jtag/rtl/motion_jtag_top.v
add_file /home/aadthithya-guru/fpga_projects/tang-nano-4k-motion-jtag/cst/motion_jtag.cst
add_file /home/aadthithya-guru/fpga_projects/tang-nano-4k-motion-jtag/scripts/timing.sdc
set_option -top_module motion_jtag_top
set_option -verilog_std sysv2017
run syn
run pnr
