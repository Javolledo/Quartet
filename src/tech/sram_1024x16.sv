// ----------------------------------------------------------------------------
// Module    : sram_1024x16
// Purpose   : one single-port memory of 1024 words. In silicon, the IHP macro. In simulation, a model with the same
//             timing.
// Interface : en_i starts an access. we_i chooses write or read.
// Latency   : rdata_o is valid one clock after a read, and keeps its value until the next read.
// ----------------------------------------------------------------------------
module sram_1024x16 (
   input  logic        clk,
   input  logic        en_i,
   input  logic        we_i,
   input  logic [9:0]  addr_i,
   input  logic [15:0] wdata_i,
   output logic [15:0] rdata_o
);

`ifdef SRAM_MACRO
   localparam logic [15:0] ALL_BITS = 16'hFFFF;

   logic re;

   assign re = !we_i;

   RM_IHPSG13_1P_1024x16_c2_bm_bist u_macro (
      .A_CLK      (clk),
      .A_MEN      (en_i),
      .A_WEN      (we_i),
      .A_REN      (re),
      .A_ADDR     (addr_i),
      .A_DIN      (wdata_i),
      .A_DLY      (1'b1),                          // the data sheet asks for a fixed 1
      .A_DOUT     (rdata_o),
      .A_BM       (ALL_BITS),
      .A_BIST_CLK (1'b0),
      .A_BIST_EN  (1'b0),
      .A_BIST_MEN (1'b0),
      .A_BIST_WEN (1'b0),
      .A_BIST_REN (1'b0),
      .A_BIST_ADDR('0),
      .A_BIST_DIN ('0),
      .A_BIST_BM  ('0)
   );
`else
   logic [15:0] mem [0:1023];

   always_ff @(posedge clk) begin : p_mem
      if (en_i) begin
         if (we_i) begin
            mem[addr_i] <= wdata_i;     // waive N-07: the memory, with the name of the macro
         end else begin
            rdata_o <= mem[addr_i];     // waive N-07: the register of the macro, inside it
         end
      end
   end
`endif

endmodule
