// I2C target, bit layer. pin 0 = SCL, 1 = SDA. The external clock moves the shifter, as in the SPI target.
// Start and stop need both pins in the same clock, which a thread cannot see. Here they are two events.
// Line 0 drives SDA open drain. Use DIV 1. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input [1:0] pin_q,
   output reg [0:0] line, output rx_bit, output reg rx_valid, output tx_stall, output reg [1:0] ev);
   wire c = pin_q[0], d = pin_q[1];
   assign tx_stall = ~(c & ~pin[0]), rx_bit = d;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         line[0] <= tx_bit | ~tx_act;                      // open drain: 1 releases the bus
         rx_valid <= pin[0] & ~c;
         ev <= {c & pin[0] & ~d & pin[1], c & pin[0] & d & ~pin[1]};   // stop, start
      end
endmodule
