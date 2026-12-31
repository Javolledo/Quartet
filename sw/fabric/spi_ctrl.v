// SPI mode 0 controller: clock, data out, and a sample strobe delayed to match the output flop and the synchroniser.
// Pin 0 data in, lines 0 clock and 1 data out. Set MID halfway through a bit. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [1:0] pin_q,
   output reg [1:0] line, output rx_bit, output reg rx_valid);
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
