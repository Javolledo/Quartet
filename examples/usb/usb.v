// USB low speed line code, both directions in one unit. Pin 0 = D+, 1 = D-. J, the idle level, is D- high.
// Line 0 = D+, 2 = D-. Lines 1 and 3 = drive, one beside each, because a pin takes its enable from the neighbour line.
// tag[0]: end of packet, where a 0 is both lines low and a 1 is J. tag[1]: the word counts for the CRC.
// tag[2]: SYNC and PID, never stuffed. The counter comes from the idle line with any value.
// The level goes out at the end of its bit, one bit late, so that the pin itself remembers the previous level.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, tx_end, tx_act, rx_mid, rx_hunt, rx_last,
   input [3:0] tag, input [1:0] pin_q,
   output [3:0] line, output rx_bit, rx_valid, tx_stall, restart, output [1:0] ev, output crc_bit, crc_valid, rx_cut);
   reg dp, dm, drive, last, body, low;
   wire six;                                       // six ones in a row: the next bit is stuffed
   wire stuff = six & ~tag[2];
   wire tx_crc = tx_end & tag[1] & ~six;
   wire one = pin_q[1] ~^ last;                     // NRZI: no change is a 1
   // The idle line is a row of ones. While the unit looks for SYNC nothing is removed, or 1 packet in 7 would lose its first bit.
   wire drop = six & ~rx_hunt & ~one;
   // Keep the error until the end. A seventh one can finish a byte with the right CRC.
   // Both lines low are not a seventh one: a packet may end after six, without the stuffed zero (7.1.9.1).
   wire seventh = six & ~rx_hunt & one;
   assign restart = pin_q[1] ^ pin[1];
   assign rx_bit = crc_bit;
   assign rx_valid = rx_mid & ~drop & ~tx_act;
   // After K, D+ falls first and D- rises last. Keep the low level one clock longer.
   wire se0 = ~pin[0] & ~pin_q[1];
   assign rx_cut = rx_mid & seventh & ~se0;
   assign ev = {rx_cut, low};
   assign tx_stall = stuff;
   assign crc_bit = tx_act ? tx_bit : one;
   assign crc_valid = rx_mid & ~drop & body | tx_crc;
   fabric_counter #(.LIMIT(6), .CLR_EN(1)) u_ones (.clk(clk), .rst_n(rst_n), .en(tx_act ? tx_end : rx_mid),
      .clr(~crc_bit), .q(), .tc(six));
   assign line = {drive, dm, drive, dp};
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin dp <= 0; dm <= 1; drive <= 0; last <= 1; body <= 0; low <= 0; end
      else begin
         if (tx_end) begin
            dm <= stuff ? ~dm : tag[0] ? tx_bit : ~(dm ^ tx_bit);
            dp <= stuff ? dm : ~tag[0] & (dm ^ tx_bit);
         end
         drive <= tx_act & (drive | tx_end);
         if (rx_mid) last <= pin_q[1];
         body <= ~rx_hunt & (body | rx_mid & rx_last);         // after the PID, which is not in the CRC
         low <= rx_mid & se0 & ~tx_act;
      end
endmodule
