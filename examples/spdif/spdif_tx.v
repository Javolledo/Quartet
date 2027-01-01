// S/PDIF transmitter: biphase mark, preambles, and UI times that are not a whole number of clocks.
// Line 0 = output. Enable FABEN, TXEN, TXSYNC. LSB first. MID = 0.
//
// One tx bit per UI (half a bit). A data bit takes two: the line changes after the first one always, after the
// second one if the bit is 1. tag[0] = 1: a preamble, one word bit per UI, 1 = the line changes.
//
// The UI: with TXSYNC the transmitter follows the receive bit timer. That timer lasts DIV clocks, or DIV + 1 if it is
// started again while it is still at 0. A pattern that repeats every few UIs gives the average:
//   tag    rate      DIV   UI in clocks                            error
//   0000   48 kHz     9    9 + 10/13 = 9.769 (ideal 9.766)         -370 ppm
//   0100   44.1 kHz  10    10 + 5/8 = 10.625 (ideal 10.629)        +400 ppm
//   1000   96 kHz     4    every first UI 5, every second 4 + 10/13   -370 ppm
// Every edge is on a clock of the chip, so the jitter is one clock, 16.7 ns, peak to peak.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input rx_mid, input [3:0] tag,
   output reg [0:0] line, output tx_stall, output restart);

   reg half;                    // the second UI of a data bit
   reg second;                  // counts UIs in pairs, for 96 kHz
   reg stretch;                 // the UI that starts gets one clock more
   reg done;                    // it has got it

   wire [3:0] q;                // place in the pattern
   wire keep = second | ~tag[3];
   fabric_counter #(.LIMIT(15), .CLR_EN(1)) u_q (.clk(clk), .rst_n(rst_n), .en(tx_end & keep),
                                                 .clr(q[3] & q[2] & ~tag[2]), .q(q), .tc());
   // short UIs: 3 of 13 (q = 0, 4, 8), or 3 of 8 (q = 0, 3, 5)
   wire short13 = ~q[1] & ~q[0] & ~(q[3] & q[2]);
   wire short8 = ~q[2] & ~q[1] & ~q[0] | ~q[2] & q[1] & q[0] | q[2] & ~q[1] & q[0];

   assign restart = rx_mid & stretch & ~done;
   assign tx_stall = ~(half | tag[0]);

   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         line <= 0; half <= 0; second <= 0; stretch <= 0; done <= 0;
      end else begin
         stretch <= ~(keep & (tag[2] ? short8 : short13));
         done <= restart;
         if (tx_end) begin
            second <= ~second;
            half <= ~half & ~tag[0];
            line[0] <= line[0] ^ (tx_bit | tx_stall);
         end
      end
endmodule
