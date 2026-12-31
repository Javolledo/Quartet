// Clear only on a sample, even after saturation.
module fabric(input clk, rst_n, rx_mid, input [3:0] pin, output [3:0] line, output rx_cut);
   fabric_counter #(.LIMIT(11), .SAT(1), .CLR_EN(1)) samples
       (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(pin[0]), .q(line), .tc(rx_cut));
endmodule
