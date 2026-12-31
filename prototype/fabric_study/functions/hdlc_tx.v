// HDLC transmitter: a zero after five ones. tag[0] = 1: flag or abort, sent without insertion. Idle line = 1.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall);
   lu_cnt #(.BITS(3), .LIMIT(5), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_bit | tag[0]), .q(), .tc(tx_stall));
   always @(posedge clk or negedge rst_n)
      if (!rst_n) line <= 1;
      else        line[0] <= ~tx_act | (tx_bit & ~tx_stall);
endmodule
