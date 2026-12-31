// JTAG controller. line 0 = TCK, 1 = TMS, 2 = TDI. pin 0 = TDO. tag[0] = 1: the word goes to TMS.
// tag[0] = 0: the word goes to TDI. The last bit of a scan is a word of one bit with tag[1] = 1: it leaves the shift state (TMS = 1).
// One bit per period. Set MID halfway. Enable FABEN, TXEN, RXEN.
module fabric (
   input clk, input rst_n, input tx_bit, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
   output reg [2:0] line, output rx_bit, output reg rx_valid);
   reg h;
   assign rx_bit = pin_q[0];
   always @(posedge clk or negedge rst_n)
      if (!rst_n) begin line <= 0; h <= 0; rx_valid <= 0; end
      else begin
         line[0] <= tx_act & ~tx_half;
         line[1] <= tag[0] ? tx_bit : tag[1];
         line[2] <= tx_bit & ~tag[0];
         h <= tx_half & tx_act;
         rx_valid <= h & ~tx_half & ~tag[0];
      end
endmodule
