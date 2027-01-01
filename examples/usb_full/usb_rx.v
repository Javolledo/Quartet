// USB full speed, receiver. Pin 0 = D+, 1 = D-, 3 = our transmitter drives the bus. J, the idle level, is D+ high.
// The unit does not look for SYNC: the first word of a packet is SYNC and PID, so that the bytes that follow are aligned.
// ev[0]: the bus has been low for two samples, 16.7 ns, more than any crossing takes. It comes early, for the answer.
// ev[1]: the packet has ended and its last word is ready.
// Line 3: the packet has an odd number of bits. All have whole bytes, so a hub has stretched the last bit into one more.
// The transmitter needs it: the CRC alone would take one damaged bit in a certain place for a stretched bit.
// Six ones right before the end are good, with or without the stuffed zero: 7.1.9.1. A seventh one is not.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_mid, rx_last, input [1:0] pin_q,
   output [3:0] line, output rx_bit, rx_valid, restart, output reg [1:0] ev, output crc_bit, crc_valid, rx_cut);
   reg last, pkt, body, odd;
   wire six;                                                   // six ones in a row: the next bit is a stuffed zero
   wire one   = pin_q[0] ~^ last;                              // NRZI: no change is a 1
   wire low   = ~pin_q[0] & ~pin_q[1] & ~pin[3];
   wire start = last & ~pin_q[0] & ~pin[3] & ~pkt;             // from J to K
   wire keep  = pkt & ~six;                                    // everything but the stuffed zero
   wire abort = pkt & six & (pin_q[0] ~^ last);                // seven ones: damaged, or a packet without end
   wire both  = ~pin[0] & ~pin[1] & ~pin_q[0] & ~pin_q[1];
   assign line = {odd, 3'b0};
   assign restart = pin[0] ^ pin_q[0];
   assign rx_bit = one;
   assign crc_bit = one;
   assign rx_valid = rx_mid & ~low & (keep | start);
   assign crc_valid = rx_mid & ~low & body & (~six | one);     // the seventh one too: it spoils the CRC of good data
   assign rx_cut = rx_mid & (low | abort);
   fabric_counter #(.LIMIT(6), .SAT(1), .CLR_EN(1)) u_ones (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~one), .q(), .tc(six));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin last <= 0; pkt <= 0; body <= 0; odd <= 0; ev <= 0; end
      else begin
         ev[0] <= both & ~pin[3];
         if (rx_mid) begin
            last  <= pin_q[0];
            pkt   <= ~low & ~abort & (pkt | start);
            body  <= pkt & ~low & (body | rx_last);            // after the PID, which is not in the CRC
            odd   <= low ? odd : start | (odd ^ keep);
            ev[1] <= low | abort;
         end
      end
endmodule
