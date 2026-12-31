// Both polarities of a register that never leaves reset state.
module fabric(input clk, rst_n, output reg [1:0] ev);
   always @(posedge clk or negedge rst_n)
      if (!rst_n) ev <= 2'b10;
      else ev <= ev;
endmodule
