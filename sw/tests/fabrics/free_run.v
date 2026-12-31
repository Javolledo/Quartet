// Implicit modulo 16. The inverted output wraps to all ones.
module fabric(input clk, rst_n, output [3:0] line);
   reg [3:0] ticks;
   always @(posedge clk or negedge rst_n)
      if (!rst_n) ticks <= 0;
      else ticks <= ticks + 1'b1;
   assign line = ~ticks;
endmodule
