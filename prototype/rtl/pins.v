// Feasibility model of the pin matrix, 14 outputs. Not simulated: it only gives the area.
// Each output has an owner thread, a source and an enable mode, all zero after reset, which leaves the pin released.
module pins (
   input clk, rst_n,
   input cmd, cmd_val, cmd_en,  input [3:0] cmd_pin,  input [2:0] cmd_thread,   // pin action of the thread in execution
   input [7:0] line,                            // outputs of the line units
   input [15:0] cfg_d, input [13:0] cfg_we,
   output reg [13:0] pin_o, pin_oe
);
   reg [13:0] val, en;
   genvar i, j;
   generate for (i = 0; i < 14; i = i + 1) begin : g
      wire [8:0] c;                             // {enable mode[1:0], line[2:0], from line, owner[2:0]}
      for (j = 0; j < 9; j = j + 1) begin : b
`ifdef CFG_FF
         reg q; always @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else if (cfg_we[i]) q <= cfg_d[j]; assign c[j] = q;
`elsif SYNTHESIS
         sg13cmos5l_dlhrq_1 u (.GATE(cfg_we[i]), .D(cfg_d[j]), .RESET_B(rst_n), .Q(c[j]));
`else
         reg q = 0; always @(posedge clk) if (cfg_we[i]) q <= cfg_d[j]; assign c[j] = q;
`endif
      end
      wire mine = cmd && (cmd_pin == i) && (cmd_thread == c[2:0]);
      wire d = c[3] ? line[c[6:4]] : val[i];
      wire [3:0] e = {!d, line[c[6:4] ^ 3'd1], 1'b1, en[i]};   // open drain, enabled by the neighbour line, always, by the thread
      always @(posedge clk or negedge rst_n)
         if (!rst_n) begin val[i] <= 0; en[i] <= 0; pin_o[i] <= 0; pin_oe[i] <= 0; end
         else begin
            if (mine) begin val[i] <= cmd_val; en[i] <= cmd_en; end
            pin_o[i] <= d; pin_oe[i] <= e[c[8:7]];
         end
   end endgenerate
endmodule
