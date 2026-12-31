// Never mistake addition by three for the hard increment.
module fabric(input clk, rst_n, output reg [2:0] line);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 0;
      else line <= line + 3;
endmodule
