// SPI mode 0 target. pin 0 = clock, 1 = data in, 2 = select, active low.
// The external clock drives the shifter: the bit timer runs at 1 and stalls until a falling edge while selected.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output reg rx_bit, rx_valid, output tx_stall);
   reg s;
   assign tx_stall = ~(s & ~pin[0]) | pin[2];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin s <= 0; line <= 0; rx_bit <= 0; rx_valid <= 0; end
      else begin
         s <= pin[0];
         line[0] <= tx_bit;
         rx_bit <= pin[1];
         rx_valid <= pin[0] & ~s & ~pin[2];
      end
endmodule
