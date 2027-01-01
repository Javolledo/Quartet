// SPDX-License-Identifier: Apache-2.0
// One wire for a strip of LEDs (WS2812B). Each bit is 11 steps of
// 7 clocks: 1.28 us. A 0 is high for 3 steps, a 1 for 6 steps.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act,
   output reg [0:0] line, output tx_stall);

   // The step. The timer of the line unit says when one ends (tx_end)
   wire [3:0] step;
   wire last;
   fabric_counter #(.LIMIT(10)) u_step (.clk(clk), .rst_n(rst_n),
      .en(tx_end), .clr(~tx_act), .q(step), .tc(last));

   // The shift register waits until the last step of the bit
   assign tx_stall = ~last;

   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 0;
      else line[0] <= tx_act & (step < 3 | tx_bit & step < 6);
endmodule
