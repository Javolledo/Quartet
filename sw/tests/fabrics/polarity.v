// Shared state with opposite line polarities.
module fabric(input clk, rst_n, tx_bit, output [3:0] line);
   reg q;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) q <= 1;
      else q <= tx_bit;
   assign line = {1'b1, 1'b0, q, ~q};
endmodule
