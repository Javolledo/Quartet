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

   reg valid;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) valid <= 0;
      else        valid <= middle & ~silent;

   assign rx_bit = pin_q[0], rx_valid = valid;
   assign crc_bit = pin_q[0], crc_valid = valid & ~rx_hunt;       // from the first bit after the start pattern
   // It does not end the last word: a byte alone would come only 57 clocks after the word before it. The program finds it in RXS.
   assign ev = {1'b0, silent};
endmodule
