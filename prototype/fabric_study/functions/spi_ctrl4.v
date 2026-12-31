// SPI controller, the four modes chosen by the thread: tag[0] = CPOL, tag[1] = CPHA. line 0 = clock, 1 = data, 2 = select, active low.
// The sample strobe is delayed to match the output flip-flop and the synchroniser.
module fab (`FABRIC_INPUTS, output reg [2:0] line, output rx_bit, output reg rx_valid);
   `PIN_Q
   reg [1:0] d;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 3'b100; d <= 0; rx_valid <= 0; end
      else begin
         line <= {~tx_act, tx_bit, tag[0] ^ (tx_act & (tx_half ~^ tag[1]))};
         d <= {d[0], tx_end};
         rx_valid <= d[1];
      end
endmodule
