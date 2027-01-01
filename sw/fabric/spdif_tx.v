// S/PDIF transmitter with preambles and parity. The transmit timer gives half a bit: at 60 MHz not a whole number of clocks, see README.md.
// tag[0] = 1: preamble, one bit per half, 1 = edge. tag[1] = 1: the bit is replaced by the parity since the preamble (a word of one bit).
// Line 0 data. Set DIV to a half bit. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input [3:0] tag,
   output reg [0:0] line, output tx_stall);
   reg half, odd;
   wire b = tag[1] ? odd : tx_bit;
   assign tx_stall = ~(half | tag[0]);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; half <= 0; odd <= 0; end
      else if (tx_end) begin
         half <= ~half & ~tag[0];
         line[0] <= line[0] ^ (b | tx_stall);
         odd <= ~tag[0] & (odd ^ (half & tx_bit));
      end
endmodule
