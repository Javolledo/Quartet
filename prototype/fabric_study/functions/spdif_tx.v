// Held-out function. S/PDIF transmitter with preambles and parity. The transmit timer gives half a bit.
// tag[0] = 1: preamble, one bit per half, 1 = edge. tag[1] = 1: the bit is replaced by the parity since the preamble (a word of one bit).
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall);
   `PIN_Q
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
