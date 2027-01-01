// ----------------------------------------------------------------------------
// Module    : jtag_sample
// Purpose   : brings the signals of the two BSCANE2 into clk and finds the rising edges of TCK.
// Interface : TCK is data here, not a clock (rule C-01). rise_o lasts one clock. bit_o and shift_o are the values
//             from the last sample before the edge, when TCK was still low, so it does not matter on which edge of
//             TCK the TAP changes them. update_o lasts one clock.
//             Needs TCK high and low for at least 4 clocks each.
// Latency   : rise_o comes 2 to 3 clocks after the edge.
// ----------------------------------------------------------------------------
module jtag_sample (
   input  logic       clk,
   input  logic       rst_n,
   input  logic       tck_i,                       // asynchronous, as all the inputs
   input  logic       tdi_i,
   input  logic       shift_i,
   input  logic       capture_i,
   input  logic       update_i,
   input  logic [1:0] sel_i,                       // USER1, USER2
   output logic       rise_o,
   output logic       bit_o,
   output logic       shift_o,
   output logic       capture_o,
   output logic       update_o,
   output logic [1:0] sel_o
);

   localparam int unsigned W = 7;

   logic [W-1:0] raw, level;
   logic         tck, tdi, shift, capture, update;
   logic [1:0]   sel;
   logic         tck_q, tdi_q, shift_q, update_q;

   assign raw = {sel_i, update_i, capture_i, shift_i, tdi_i, tck_i};

   input_sync #(
      .W(W)
   ) u_sync (
      .clk(clk),
      .pin_i(raw),
      .level_o(level)
   );

   assign {sel, update, capture, shift, tdi, tck} = level;

   always_ff @(posedge clk or negedge rst_n) begin : p_reg
      if (!rst_n) begin
         tck_q    <= 1'b0;
         tdi_q    <= 1'b0;
         shift_q  <= 1'b0;
         update_q <= 1'b0;
      end else begin
         tck_q    <= tck;
         tdi_q    <= tdi;
         shift_q  <= shift;
         update_q <= update;
      end
   end

   assign rise_o    = tck && !tck_q;
   assign bit_o     = tdi_q;
   assign shift_o   = shift_q;
   assign capture_o = capture;
   assign update_o  = update && !update_q;
   assign sel_o     = sel;

endmodule
