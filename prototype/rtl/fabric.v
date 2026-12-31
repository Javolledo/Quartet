// Feasibility model: 16 LUT4 with a half-populated input crossbar.
// Two combinational levels: LUTs 8-15 may read LUTs 0-7 before their register, so no loop can exist.
// Each of the 12 outputs takes one of three LUTs or constant 0, so an all-zero configuration does nothing.
module fabric (input clk, rst_n, input [15:0] x, output [11:0] s, input [15:0] cfg_d, input [34:0] cfg_we);
   localparam LB = 33, TB = 16*LB + 24;
   wire [TB-1:0] c;
   genvar i, k, j;
   generate for (i = 0; i < TB; i = i + 1) begin : cfg
`ifdef CFG_FF
      reg q; always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (cfg_we[i/16]) q <= cfg_d[i%16]; assign c[i] = q;
`elsif SYNTHESIS
      sg13cmos5l_dlhrq_1 u (.GATE(cfg_we[i/16]), .D(cfg_d[i%16]), .RESET_B(rst_n), .Q(c[i]));
`else
      reg q = 0; always @(posedge clk) if (cfg_we[i/16]) q <= cfg_d[i%16]; assign c[i] = q;
`endif
   end endgenerate
`include "xbar.vh"
   reg [15:0] r;  wire [15:0] l, y;
   generate for (i = 0; i < 16; i = i + 1) begin : le
      wire [LB-1:0] b = c[i*LB +: LB];
      wire [3:0] a;
      wire [31:0] src = {r[15:8], (i >= 8) ? y[7:0] : r[7:0], x};
      for (k = 0; k < 4; k = k + 1) begin : in
         wire [15:0] v;
         for (j = 0; j < 16; j = j + 1) begin : m assign v[j] = src[XT[(k*16+j)*5 +: 5]]; end
         assign a[k] = v[b[16+k*4 +: 4]];
      end
      assign l[i] = b[a];                       // truth table is b[15:0]
      assign y[i] = (i < 8 && b[32]) ? l[i] : r[i];
      always @(posedge clk or negedge rst_n) if (!rst_n) r[i] <= 1'b0; else r[i] <= l[i];
   end
   for (i = 0; i < 12; i = i + 1) begin : sk
      wire [3:0] v = {y[12+i%4], y[8+i%4], y[4+i%4], 1'b0};
      assign s[i] = v[c[16*LB+2*i +: 2]];
   end endgenerate
endmodule
