// I2S controller. line 0 = bit clock, 1 = word select, 2 = data out. pin 0 = data in. tag[0] = channel of the word being sent.
// The data goes one bit later than the word select, and the received words start at the same place.
// Use a bit per period, MID halfway, MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid, output rx_cut);
   reg w;                                       // w: word select one bit later
   assign rx_cut = rx_valid & (w ^ line[1]), rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; w <= 0; rx_valid <= 0; end
      else begin
         line[0] <= tx_act & ~tx_half;
         line[1] <= tag[0];
         if (tx_end) line[2] <= tx_bit;
         rx_valid <= tx_end;
         if (rx_valid) w <= line[1];
      end
endmodule
