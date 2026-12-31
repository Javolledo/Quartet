// I2S target: bit clock (pin 0), data (pin 1) and word select (pin 2) come from outside. line 0 = data out, changes at the falling edge.
// A change of the word select closes the word after the current bit. The bits of a slot that do not fit in the word are lost. ev[0]: a left word begins. ev[1]: a right word begins.
// Set DIV 1 and MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_last, input [1:0] pin_q,
   output reg [0:0] line, output rx_bit, output reg rx_valid, output tx_stall, rx_cut, output [1:0] ev);
   reg w, w1, full;
   wire c = pin_q[0];
   assign tx_stall = ~(c & ~pin[0]);
   assign rx_cut = w ^ w1, rx_bit = pin_q[1];
   assign ev = {rx_cut & w, rx_cut & ~w};
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin full <= 0; w <= 0; w1 <= 0; line <= 0; rx_valid <= 0; end
      else begin
         if (~tx_stall) line[0] <= tx_bit & tx_act;
         rx_valid <= pin[0] & ~c & ~full;
         full <= ~rx_cut & (full | (rx_valid & rx_last));
         if (pin[0] & ~c) w <= pin[2];
         w1 <= w;
      end
endmodule
