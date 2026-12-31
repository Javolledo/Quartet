// The IHP macro behind a plain interface. Without the macro (define NO_SRAM) a model for lint and simulation.
`default_nettype none
module sram_1024x16 (input wire clk, en, we, input wire [9:0] addr, input wire [15:0] d, output wire [15:0] q);
`ifdef NO_SRAM
   reg [15:0] mem [0:1023], r;
   always @(posedge clk) if (en) begin if (we) mem[addr] <= d; else r <= mem[addr]; end
   assign q = r;
`else
   RM_IHPSG13_1P_1024x16_c2_bm_bist u_mem (
      .A_CLK(clk), .A_MEN(en), .A_WEN(we), .A_REN(~we), .A_ADDR(addr), .A_DIN(d), .A_DLY(1'b1), .A_DOUT(q), .A_BM(16'hFFFF),
      .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
      .A_BIST_ADDR(10'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
`endif
endmodule
