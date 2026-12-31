// ----------------------------------------------------------------------------
// Module    : cfg_word
// Purpose   : configuration bits that are written together. The kind of cell is chosen here and nowhere else.
// Interface : we_i comes straight from a flip-flop. data_i keeps its value in the clock of we_i and in the next one. With both,
//             a latch is safe: its gate has no glitches, and its data does not change while it closes.
// Latency   : none. word_o is already data_i in the clock of we_i, with latches and with flip-flops.
// ----------------------------------------------------------------------------
module cfg_word #(
   parameter int unsigned W = 16
) (
   input  logic         clk,
   input  logic         rst_n,
   input  logic         we_i,
   input  logic [W-1:0] data_i,
   output logic [W-1:0] word_o
);

`ifdef CFG_LATCH
   for (genvar i = 0; i < W; i++) begin : g_bit
      sg13cmos5l_dlhrq_1 u_latch (.GATE(we_i), .D(data_i[i]), .RESET_B(rst_n), .Q(word_o[i]));
   end

   logic unused_clk;
   assign unused_clk = clk;
`else
   logic [W-1:0] word_q;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         word_q <= '0;
      end else if (we_i) begin
         word_q <= data_i;
      end
   end

   assign word_o = we_i ? data_i : word_q;         // the same clock as an open latch
`endif

endmodule
