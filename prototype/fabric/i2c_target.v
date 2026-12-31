// I2C target, bit layer. pin 0 = SCL, 1 = SDA. The external clock moves the shifter, as in the SPI target.
// Start and stop need both pins in the same clock, which a thread cannot see. Here they are two events.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output reg rx_bit, rx_valid, output tx_stall, output reg [1:0] ev);
   reg c, d;
   assign tx_stall = ~(c & ~pin[0]);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin c <= 0; d <= 0; line <= 0; rx_bit <= 0; rx_valid <= 0; ev <= 0; end
      else begin
         c <= pin[0];  d <= pin[1];
         line[0] <= tx_bit | ~tx_act;                      // open drain: 1 releases the bus
         rx_bit <= pin[1];  rx_valid <= pin[0] & ~c;
         ev <= {c & pin[0] & ~d & pin[1], c & pin[0] & d & ~pin[1]};   // stop, start
      end
endmodule
