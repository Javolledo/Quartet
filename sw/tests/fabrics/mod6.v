// Wrap after six accepted transmit bits.
module fabric(input clk, rst_n, tx_end, output reg [2:0] line);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 0;
      else if (tx_end) line <= line == 5 ? 0 : line + 1;
endmodule
