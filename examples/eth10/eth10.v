// 10BASE-T line code, both directions at the same time, 6 clocks per bit: DIV 6, MID 3.
// Pin 0 = positive wire of the receive pair. Lines 0 and 1 = positive and negative wire of the transmit pair.
module fabric (
   input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_half, input tx_act,
   input rx_hunt, input [3:0] tag,
   output [3:0] line, output rx_bit, output rx_valid, output [1:0] ev,
   output crc_bit, output crc_valid);

   // Manchester code. In a raw word a 1 is a positive level for the whole bit, and a 0 is silence: link pulses, the end of a
   // frame and the gap after it.
   wire raw   = tag[0];
   wire level = tx_bit ^ tx_half;
   assign line = {2'b00, tx_act & ~raw & ~level, tx_act & (raw ? tx_bit : level)};

   // Every bit has an edge in its middle, and the level after it is the bit. An edge comes from the middle if it is at least
   // 5 clocks after the last one that did. After 8 clocks without one there is no carrier, and the next edge only starts the count.
   wire [3:0] since;
   wire silent;
   wire change = pin[0] ^ pin_q[0];
   wire middle = change & since[2];
   fabric_counter #(.LIMIT(7), .SAT(1)) u_since (.clk(clk), .rst_n(rst_n), .en(1'b1), .clr(middle), .q(since), .tc(silent));

   // After a frame there can be up to 7 bits that do not belong to it. So the CRC gets every bit 7 bits late, and in the silence
   // after the frame the program lets it have the rest of the last whole byte: one bit for each change of HUNT. The first 7 bits
   // that it gets are the end of the start pattern, and the seed takes them into account.
   reg valid, hunt;
   reg [6:0] late;
   wire more = hunt ^ rx_hunt;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin
         valid <= 0; hunt <= 0; late <= 0;
      end else begin
         valid <= middle & ~silent;
         hunt  <= rx_hunt;
         if (valid | silent & more) late <= {late[5:0], pin_q[0]};
      end

   assign rx_bit = pin_q[0], rx_valid = valid;
   assign crc_bit = late[6], crc_valid = silent ? more : valid & ~rx_hunt;
   // It does not end the last word: a byte alone would come only 57 clocks after the word before it. The program finds it in RXS.
   assign ev = {1'b0, silent};
endmodule
