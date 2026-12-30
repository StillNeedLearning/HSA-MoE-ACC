# Internal register-to-register baseline only. No system I/O delay budget yet.
create_clock -name core_clk -period 10.000 [get_ports clk]
