// SWD controller, bit layer. line 0 = clock, 1 = data, 2 = drive the data line. pin 0 = data. tag[0] = 1: this word is ours.
// A turnaround is a word of one bit that nobody drives. The target changes its data after the rising edge, so the line is read just before it.
// Set MID halfway through a bit, LSB first. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid);
   reg h;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; h <= 0; rx_valid <= 0; end
      else begin
         line <= {tx_act & tag[0], tx_bit, tx_act & ~tx_half};
         h <= tx_half & tx_act;
         rx_valid <= h & ~tx_half & ~tag[0];   // only the words of the target are stored
      end
endmodule
