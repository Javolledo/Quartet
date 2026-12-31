// SPI mode 0 controller: clock, data out, and a sample strobe delayed to match the output flop and the synchroniser.
module fab (`FABRIC_INPUTS, output reg [1:0] line, output rx_bit, output reg rx_valid);
   `PIN_Q
   reg [1:0] d;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; d <= 0; rx_valid <= 0; end
      else begin
         line <= {tx_bit, tx_act & ~tx_half};
         d <= {d[0], tx_end};
         rx_valid <= d[1];
      end
endmodule
