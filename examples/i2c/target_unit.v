// I2C target, bit layer. pin 0 = SCL, 1 = SDA. The edges of SCL move the shifter, so the thread works byte by byte.
// Line 0 drives SDA open drain. Use DIV 1.
//
// Both wires go through a filter, as UM10204 asks for spikes of 50 ns. SCL counts when four samples in a row agree:
// three clocks of 60 MHz never do. SDA counts when it has differed for six, one later than SCL, so that data that
// changes as SCL falls is not taken for a START or a STOP.
//
// SDA changes only while SCL is low, whenever the thread writes a word: the shifter advances on the rise of SCL, and
// the line takes the new bit when SCL is low again. START and STOP are events 0 and 1. START restarts the unit.
// TXC tag 1: the acknowledge of the chip, a clock that the receiver does not count. Tag 2: a byte that is sent with
// a released ninth bit. If SDA is high there, the controller refused it and the line stays released.
// From a START to the first rise of SCL the unit stays restarted: a word that the thread writes just after the START,
// for the transfer that ended, is dropped. Sent, it would keep the shifter for nine clocks and delay the acknowledge
// of the address.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_last, input [3:0] tag,
   input [1:0] pin_q, output [0:0] line, output rx_bit, output rx_valid, output tx_stall, output restart,
   output [1:0] ev);
   // Flip-flops start at 0. low = 0 releases SDA before the first clock of SCL.
   reg eq1, eq2, took, scl, sda, refused, fresh, low;
   wire same = pin[0] ~^ pin_q[0];
   wire rise = took & pin_q[0] & ~scl;
   wire due;                                            // SDA has differed from its clean value five times
   fabric_counter #(.LIMIT(5)) u_sda (.clk(clk), .rst_n(rst_n), .en(1'b1), .clr(pin[1] ~^ sda), .q(), .tc(due));
   wire start = due & scl & sda & ~pin[1], stop = due & scl & ~sda & pin[1];
   assign ev = {stop, start};
   assign restart = start | (fresh & ~rise);
   assign rx_bit = sda, rx_valid = rise & ~(tx_act & tag[0]);
   assign tx_stall = ~rise;
   assign line[0] = ~low;                               // open drain: 1 releases the bus
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin eq1 <= 0; eq2 <= 0; took <= 0; scl <= 0; sda <= 0; end
      else begin
         eq1 <= same; eq2 <= eq1;
         took <= same & eq1 & eq2;
         scl <= took ? pin_q[0] : scl;
         sda <= due ? pin[1] : sda;
      end
   always @(posedge clk or negedge rst_n)
      if (!rst_n) refused <= 0;
      else refused <= ~start & (refused | (rise & rx_last & sda & tag[1]));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) fresh <= 0;
      else fresh <= start | (fresh & ~rise);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) low <= 0;
      else low <= scl ? low : tx_act & ~tx_bit & ~refused;
endmodule
