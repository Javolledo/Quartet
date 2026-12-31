// A five-input enable cannot feed the hard counter in one clock.
module fabric(input clk, rst_n, tx_end, input [3:0] pin, output rx_valid);
   fabric_counter #(.LIMIT(3)) pulses (.clk(clk), .rst_n(rst_n),
       .en(tx_end & (&pin)), .clr(1'b0), .q(), .tc(rx_valid));
endmodule
