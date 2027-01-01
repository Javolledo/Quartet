// The eFPGA as wires: no gate and no flip-flop. What is left is a plain shift register with a bit timer.
// Pin 0 = RX, line 0 = TX, upside down, because the unit idles at 0. The thread holds the bit timer and the count of bits at 0 with tag[0]. ALIGN makes `restart` clear the count.
module fabric(input [0:0] pin, input tx_bit, rx_mid, input [0:0] tag, output [0:0] line, output rx_bit, rx_valid, restart);
   assign rx_bit = pin[0], rx_valid = rx_mid, restart = tag[0], line = ~tx_bit;
endmodule
