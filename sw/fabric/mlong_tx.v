// Manchester with a long sync, transmitter. line 0 and 1 = the level and its complement, both 0 when quiet. The transmit timer gives half a bit.
// tag[0] = 1: the bits go to the line as they are, one per half: the sync, 111000 or 000111. tag[1] = 1: the bit is the odd parity.
// Manchester: a one is high and then low.
// Set DIV to a half bit. Enable FABEN, TXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_act, input [3:0] tag,
   output reg [1:0] line, output tx_stall);
   reg second, odd;
   wire b = tag[1] ? odd : tx_bit;
   wire level = b ^ second;
   assign tx_stall = ~(second | tag[0]);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; second <= 0; odd <= 0; end
      else begin
         line <= {tx_act & ~level, tx_act & level};
         if (tx_end) second <= tx_stall;
         if (tx_end) odd <= tag[0] | (odd ^ (second & tx_bit));
      end
endmodule
