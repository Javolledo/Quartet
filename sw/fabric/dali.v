// DALI (IEC 62386): Manchester at 1200 bit/s on a shared bus, 1 = low then high, idle high. pin 0 = bus, line 0 = bus.
// Receiver as in the biphase codes: the edge in the middle of the bit carries the data and opens a window at rx_mid.
// After a pause the first edge is the start of the start bit, not its middle.
// ev[0]: the bus is low while we release it, a collision. ev[1]: the line is quiet, end of frame.
// Set DIV to one bit and MID between half and one bit. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_end, input tx_half, input tx_act, input rx_mid, input rx_end, input [1:0] pin_q,
   output reg [0:0] line, output restart, output reg rx_bit, rx_valid, output [1:0] ev);
   reg open, quiet, clash;
   assign ev = {quiet, clash};
   assign restart = open & (pin_q[0] ^ pin[0]);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 1; open <= 0; rx_bit <= 0; rx_valid <= 0; quiet <= 0; clash <= 0; end
      else begin
         line[0] <= ~tx_act | (tx_bit ^ tx_half);
         open <= restart ? quiet : open | rx_mid;
         quiet <= ~restart & (quiet | (rx_end & open));
         rx_valid <= restart & ~quiet;
         if (restart) rx_bit <= pin[0];
         clash <= tx_end & line[0] & ~pin_q[0];
      end
endmodule
