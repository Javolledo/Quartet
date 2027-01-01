// ----------------------------------------------------------------------------
// Module    : input_sync
// Purpose   : two flip-flops for each asynchronous input.
// Interface : pin_i is asynchronous, level_o belongs to clk. There is no reset on purpose: the reset pin is low for
//             at least four clocks, so the first level that the chip sees is already the one of the pin (spec,
//             section 13).
// Latency   : in clock c, level_o is the level that the pin had at rising edge c - 1.
// ----------------------------------------------------------------------------
module input_sync #(
   parameter int unsigned W = 1
) (
   input  logic         clk,
   input  logic [W-1:0] pin_i,
   output logic [W-1:0] level_o
);

   logic [W-1:0] pin_q1, pin_q2;

   always_ff @(posedge clk) begin : p_reg          // waive C-04: see the header
      pin_q1 <= pin_i;
      pin_q2 <= pin_q1;
   end

   assign level_o = pin_q2;

endmodule
