// NEC infrared remote transmitter for Linux gpio-ir-recv (active low, open drain: 1 releases).
// LSB first, DIV = 2250 clocks (37.5 us at 60 MHz); counter /15 gives one exact 562.5 us NEC unit.
// tag[0] = 0: raw 562.5 us units (header 16 low + 8 high, repeat 16 low + 4 high, trailer 1 low).
// tag[0] = 1: NEC pulse-distance bits: 1 unit low + 1 unit high for 0, 1 unit low + 3 units high for 1.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act, input [0:0] tag,
   output reg [0:0] line, output tx_stall);
   wire u15;
   reg [1:0] phase;
   fabric_counter #(.LIMIT(14)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_act), .q(), .tc(u15));
   wire unit_end = tx_end & u15;
   wire bit_done = phase[0] & (phase[1] | ~tx_bit);
   assign tx_stall = ~unit_end | (tag[0] & ~bit_done);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; phase <= 0; end
      else begin
         if (~tx_act | ~tag[0]) phase <= 0;
         else if (unit_end) phase <= bit_done ? 2'd0 : (phase + 2'd1);
         line[0] <= ~tx_act | (tag[0] ? (phase[1] | phase[0]) : tx_bit);
      end
endmodule
