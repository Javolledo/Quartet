// rx_last to line 0 through two LUTs: seven inputs do not fit in one. The other six are 0 (tag, and PSEL 15).
// Line 1: the same value one clock later.
module fabric (
   input clk, input rst_n, input [3:0] pin, input rx_end, input rx_last, input [3:0] tag,
   output [1:0] line, output rx_bit, rx_valid);
   reg q;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) q <= 0;
      else        q <= rx_last;
   assign line[0] = rx_last ^ tag[0] ^ tag[1] ^ tag[2] ^ tag[3] ^ pin[0] ^ pin[1];
   assign line[1] = q;
   assign rx_bit = 0, rx_valid = rx_end;
endmodule
