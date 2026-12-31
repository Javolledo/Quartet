// Two-wire return-to-zero transmitter. A one is a pulse on line 0 in the first half of the bit, a zero a pulse on line 1.
// tag[0] = 1: this bit is the odd parity of the bits since the last pause (a word of one bit).
// Set MID halfway through a bit. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag,
   output reg [1:0] line);
   reg odd;                                     // 1 while the number of ones is even: the parity bit that is needed
   wire b = tag[0] ? odd : tx_bit;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; odd <= 1; end
      else begin
         line <= {tx_act & tx_half & ~b, tx_act & tx_half & b};
         odd <= ~tx_act | (odd ^ (tx_end & tx_bit & ~tag[0]));
      end
endmodule
