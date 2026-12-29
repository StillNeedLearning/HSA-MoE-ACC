// MXU 协议检查 / MXU protocol monitor. FRZ-003,004,005,009.
// B 串行实现。这里检查的是公开接口，内部 FIFO 的安全性另由本地断言保证。
module hsa_mxu_sva (
  input logic clk, rst, start, rdy, go, done,
  input logic a_req, a_gnt, b_req, b_gnt,
  input logic [31:0] a_addr, b_addr,
  input logic [7:0] ren, wen,
  input logic [255:0] raddr, waddr, wdata,
  input logic t_gnt, lost, act_use, starve,
  input hsa_types_pkg::perf_t perf
);
  logic busy, released;
  hsa_types_pkg::perf_t shadow;
  // 只看端口，独立重建计数。busy 从 start 的下一拍起计，done 拍不计。
  always_ff @(posedge clk) begin
    if (rst) shadow <= '0;
    else begin
      assert (perf === shadow) else $fatal(1,"MXU performance counters diverged");
      shadow.valid <= 1'b1;
      if (busy && !done) shadow.busy_cycles <= shadow.busy_cycles + 1'b1;
      if ((busy && !released && !go) || starve || ((|ren) && lost) || ((|wen) && !t_gnt))
        shadow.stall_cycles <= shadow.stall_cycles + 1'b1;
      if ((|wen) && t_gnt) shadow.commits <= shadow.commits + 1'b1;
    end
  end
  always_ff @(posedge clk) begin
    if (rst) begin
      busy <= 0;
      released <= 0;
    end else begin
      if (start) begin
        assert (rdy && !busy) else $fatal(1,"start not accepted");
        busy <= 1;
      end
      if (go) begin
        assert (busy && !released) else $fatal(1,"go before start or repeated");
        released <= 1;
      end
      if (done) begin
        assert (busy && released) else $fatal(1,"unexpected done");
        released <= 0;
        busy <= 0;
      end
      if (!released && !go) begin
        assert (!(act_use || (|ren) || (|wen))) else $fatal(1,"access before go");
      end
      if (!busy) assert (!(a_req || b_req)) else $fatal(1,"idle request");
    end
  end
  assert property (@(posedge clk) disable iff (rst)
    a_req && !a_gnt |=> a_req && $stable(a_addr));
  assert property (@(posedge clk) disable iff (rst)
    b_req && !b_gnt |=> b_req && $stable(b_addr));
  assert property (@(posedge clk) disable iff (rst)
    (|wen) && !t_gnt |=> $stable({wen,waddr,wdata}));
  assert property (@(posedge clk) disable iff (rst)
    (|ren) && lost |=> $stable({ren,raddr}));
endmodule
