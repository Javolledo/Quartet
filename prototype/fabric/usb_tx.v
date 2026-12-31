// USB transmitter line coding: NRZI with bit stuffing.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall);
   reg [2:0] n;
   assign tx_stall = (n == 3'd6);
   wire b = tx_bit & ~tx_stall;
   always @(posedge clk or negedge rst_n)
      if (!rst_n)      begin line <= 1; n <= 0; end
      else if (tx_end) begin line[0] <= b ? line[0] : ~line[0]; n <= b ? n + 3'd1 : 3'd0; end
endmodule
