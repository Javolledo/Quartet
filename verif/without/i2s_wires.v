// The eFPGA as wires: no gate and no flip-flop. Pin 0 = SD, pin 1 = SCK.
// While SCK is high it holds the bit timer at 0. So MID = 1 comes one clock after the first look that sees SCK low, whatever SCK does then.
module fabric(input [1:0] pin, input rx_mid, output rx_bit, rx_valid, restart);
   assign rx_bit = pin[0], rx_valid = rx_mid, restart = pin[1];
endmodule
