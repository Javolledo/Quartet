// S/PDIF receiver: biphase mark decoder. Pin 0 = input. Enable FABEN, RXEN. LSB first, 16-bit words.
//
// The receive bit timer starts again at every edge, so it measures the time between two edges in UI (half a bit):
// 1 UI, 2 UI or 3 UI. MID lies between 1 and 2 UI, DIV - 1 between 2 and 3 UI. Only edges count, so the polarity of
// the line does not matter, and the receiver follows the clock of the source.
//   data:      2 UI is a 0. Two of 1 UI are a 1.
//   preamble:  3 UI never happens in data. The four intervals from there on give one bit each: 1 if the first, the
//              second or the fourth was 3 UI, and for the third, 1 if the second was longer than 1 UI.
//              B = 1001, M = 0111, W = 0101 (first bit in bit 0).
// So every subframe is 32 bits, two words: [preamble code, slots 4-15] and [slots 16-31]. A word that a preamble
// finds unfinished is cut. ev[0] rises at the end of a preamble: the word that follows is a first word.
// An interval that the code does not have leaves the word with a length that the thread refuses:
//   data:      one of 1 UI and then one of 2 UI cuts the word.
//   preamble:  a third interval that is not 1 UI, or a second and a fourth that no preamble has together, gives no
//              bit, so the subframe comes out short.
module fabric (
   input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input rx_mid, input rx_end,
   output restart, output rx_bit, output rx_valid, output rx_cut, output [0:0] ev);

   wire edge_seen = pin[0] ^ pin_q[0];
   assign restart = edge_seen;

   reg past_mid, past_end;      // the timer has passed MID, DIV - 1 since the last edge
   reg prev_mid;                // past_mid of the interval before
   reg half;                    // data: one interval of 1 UI seen. Preamble: the second interval was 3 UI
   wire [3:0] n;                // intervals of a preamble that have ended, 0 outside one
   wire pre = n[0] | n[1];
   wire third = ~n[0] & n[1];

   fabric_counter #(.LIMIT(3)) u_n (.clk(clk), .rst_n(rst_n), .en(edge_seen & (pre | past_end)), .clr(1'b0), .q(n), .tc());

   wire wrong = n[1] & (n[0] ? past_mid == half : past_mid);          // in a preamble
   wire broken = edge_seen & half & past_mid & ~past_end & ~pre;      // in data

   assign rx_valid = edge_seen & (pre | past_end | (past_mid ^ half)) & ~wrong;
   assign rx_bit = third ? prev_mid : past_end | (~pre & ~past_mid);
   assign rx_cut = (rx_end & ~pre & ~edge_seen) | broken;
   assign ev[0] = edge_seen & n[0] & n[1];

   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         past_mid <= 0; past_end <= 0; prev_mid <= 0; half <= 0;
      end else begin
         past_mid <= ~edge_seen & (past_mid | rx_mid);
         past_end <= ~edge_seen & (past_end | rx_end);
         if (edge_seen) prev_mid <= past_mid;
         if (edge_seen) half <= n[0] ? ~n[1] & past_end : n[1] ? half : ~past_mid & ~half;
      end
endmodule
