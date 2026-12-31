// USB transmitter line coding: NRZI with bit stuffing. From ../fabric/usb_tx.v, with the counter as an instance.
module fab (`FABRIC_INPUTS, output reg [0:0] line, output tx_stall);
   wire b = tx_bit & ~tx_stall;
   lu_cnt #(.BITS(3), .LIMIT(6), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(tx_end), .clr(~tx_bit), .q(), .tc(tx_stall));
   always @(posedge clk or negedge rst_n)
      if (!rst_n)      line <= 1;
      else if (tx_end) line[0] <= b ? line[0] : ~line[0];
endmodule
