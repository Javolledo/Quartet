// A direct route with no LUTs.
module fabric(input [1:0] pin_q, output rx_bit);
   assign rx_bit = pin_q[1];
endmodule
