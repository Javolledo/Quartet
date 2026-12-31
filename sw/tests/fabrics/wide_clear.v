// Clear has priority even on clocks that do not count.
module fabric(input clk, rst_n, rx_end, tx_act, input [3:0] pin, output rx_bit);
   fabric_counter #(.LIMIT(2)) samples (.clk(clk), .rst_n(rst_n),
       .en(rx_end), .clr(tx_act & (|pin)), .q(), .tc(rx_bit));
endmodule
