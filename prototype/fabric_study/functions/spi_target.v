// SPI mode 0 target. pin 0 = clock, 1 = data in, 2 = select, active low.
// The external clock drives the shifter: the bit timer runs at 1 and stalls until a falling edge while selected.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output rx_bit, output reg rx_valid, output tx_stall);
   `PIN_Q
   assign tx_stall = ~(pin_q[0] & ~pin[0]) | pin[2], rx_bit = pin_q[1];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; rx_valid <= 0; end
      else begin
         line[0] <= tx_bit;
         rx_valid <= pin[0] & ~pin_q[0] & ~pin[2];
      end
endmodule
