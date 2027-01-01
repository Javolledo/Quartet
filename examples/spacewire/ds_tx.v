// Data-strobe transmitter. Line 0 = data, 1 = strobe. tag[3] changes with each word.
// In its first bit the word brings a copy of the control flag. tag[0]: the word begins with ESC (NULL, time code).
module fabric (
   input clk, input rst_n, input tx_bit, tx_end, tx_act, tx_half, input [3:0] tag,
   output [3:0] line, output [0:0] ev);
   // Only the actual FCT sets tag[2]. Return the grant on its fourth edge.
   reg [2:0] grant;
   reg d, s, seen, flag, par;
   wire go    = tx_act & tx_half;                              // MID = 1: the first clock of a bit
   wire first = tag[3] ^ seen;
   wire b     = first ? ~(par ^ tx_bit) : tx_bit;
   always @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
         grant <= 3'b000;
         d <= 0;
         s <= 0;
         seen <= 0;
         flag <= 0;
         par <= 0;
      end else if (go) begin
         grant <= {grant[1:0], first & tag[2]};
         d    <= b;
         s    <= s ^ (b ~^ d);
         seen <= tag[3];
         flag <= first;
         par  <= flag ? tag[0] : par ^ tx_bit;
      end
      else if (tag[1]) begin
         // With TXEN clear, the thread takes S low before resetting D.
         s <= 0;
      end
   end
   assign ev[0] = go & grant[2];
   assign line = {2'b0, s, d};
endmodule
