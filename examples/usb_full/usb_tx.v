// USB full speed, transmitter. Line 0 = D+, 2 = D-. Lines 1 and 3 = drive, one beside each, because a pin takes its
// enable from the neighbour line. Needs MID = 1: tx_half is then the first clock of a bit, and the level changes there.
// tag[0]: end of packet, where a 0 is both lines low and a 1 is J. tag[1]: the word counts for the CRC.
// tag[2]: this packet only goes out if pin 0, line 3 of the receiver, says that the last bit was stretched.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, tx_end, tx_half, tx_act, input [3:0] tag,
   output [3:0] line, output tx_stall, crc_bit, crc_valid);
   reg dp, dm, drive, stuffed;                                 // stuffed: this bit time went to a stuffed zero
   wire six;
   wire first = tx_half & tx_act;
   wire begins = ~tag[0] & (~tag[2] | pin[0]);
   assign tx_stall = stuffed;
   assign crc_bit = tx_bit;
   assign crc_valid = tx_end & tag[1] & ~stuffed;
   fabric_counter #(.LIMIT(6), .CLR_EN(1)) u_ones (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_bit | stuffed), .q(), .tc(six));
   assign line = {drive, dm, drive, dp};
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin dp <= 1; dm <= 0; drive <= 0; stuffed <= 0; end
      else begin
         drive <= tx_act & (drive | begins);
         if (first) begin
            dp <= six ? ~dp : tag[0] ? tx_bit : dp ~^ tx_bit;
            dm <= six ? dp : ~tag[0] & (dp ^ tx_bit);
            stuffed <= six;
         end
      end
endmodule
