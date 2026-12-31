// I2C target, bit layer. pin 0 = SCL, 1 = SDA. The edges of SCL move the shifter, so the thread works byte by byte.
// Line 0 drives SDA open drain. Use DIV 1.
//
// SDA changes only while SCL is low, whenever the thread writes a word: the shifter advances on the rise of SCL, and
// the line takes the new bit when SCL is low again. START and STOP are events 0 and 1, and both restart the unit.
// TXC tag 1: the acknowledge of the chip, a clock that the receiver does not count. Tag 2: a byte that is sent with
// a released ninth bit. If SDA is high there, the controller refused it and the line stays released.
// From a START or a STOP to the first rise of SCL the line is released as well: a word that the thread wrote just
// after one, for the transfer that ended, goes by without being seen.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_last, input [3:0] tag,
   input [1:0] pin_q, output [0:0] line, output rx_bit, output rx_valid, output tx_stall, output restart,
   output [1:0] ev);
   wire scl = pin[0], sda = pin[1], scl_was = pin_q[0], sda_was = pin_q[1];
   wire start = scl & scl_was & sda_was & ~sda, stop = scl & scl_was & ~sda_was & sda;
   wire rise = scl & ~scl_was;
   reg refused, fresh, low;      // flip-flops start at 0: low = 0 releases SDA before the first clock of SCL
   assign ev = {stop, start};
   assign restart = start | stop;
   assign rx_bit = sda_was, rx_valid = rise & ~(tx_act & tag[0] & ~fresh);
   assign tx_stall = ~rise;
   assign line[0] = ~low;                                             // open drain: 1 releases the bus
   always @(posedge clk or negedge rst_n)
      if (!rst_n) refused <= 0;
      else refused <= ~restart & (refused | (rise & rx_last & sda & tag[1]));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) fresh <= 0;
      else fresh <= restart | (fresh & ~rise);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) low <= 0;
      else low <= scl ? low : tx_act & ~tx_bit & ~refused & ~fresh;
endmodule
