// A terminal count that is always true.
module fabric(input clk, rst_n, output rx_valid);
   fabric_counter #(.LIMIT(0)) zero (.clk(clk), .rst_n(rst_n),
       .en(1'b1), .clr(1'b0), .q(), .tc(rx_valid));
endmodule
