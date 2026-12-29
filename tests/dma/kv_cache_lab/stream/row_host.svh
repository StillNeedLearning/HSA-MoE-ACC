// Resolve the local V and scale offsets after QST row translation,
// before the existing AW/AR slices. K is adjacent to every V allocation.
localparam [31:0] END_BASE=32'h23450100;
wire [39:0] phys_aw,phys_ar;
wire [31:0] host_wa,host_ra;
wire host_bad_base,host_free,host_owned,host_safe,host_fail;
reg host_init=0,host_hold=0;
integer ext_head,misuse;
function automatic [31:0] unpack_host(input [31:0] a);
  integer h,d;
  begin
   h=(a-END_BASE)/67584;d=(a-END_BASE)%67584;
   if(a<END_BASE || h>3 || d<33792)unpack_host=32'hffff_ffff;
   else unpack_host=d<66560 ? h*32768+d-33792:131072+h*1024+d-66560;
  end
endfunction
initial begin
   if(!$value$plusargs("observer=%d",ext_head) || ext_head<0 || ext_head>3 ||
      !$value$plusargs("misuse=%d",misuse) || misuse<0 || misuse>3)$fatal(1,"observer arguments");
end
