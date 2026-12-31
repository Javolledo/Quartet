// SPI controller, the four modes chosen by the thread: tag[0] = CPOL, tag[1] = CPHA. line 0 = clock, 1 = data, 2 = select, active low.
// The sample strobe is delayed to match the output flip-flop and the synchroniser.
// Pin 0 data in. Set MID halfway through a bit. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid);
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
