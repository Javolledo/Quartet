// The eFPGA as wires: no gate of two inputs and no flip-flop. Pin 0 = SD, pin 1 = SCK.
// While SCK is low it holds the bit timer at 0, and MID = 1 is one clock after the rising edge.
module fabric(input [1:0] pin, input rx_mid, output rx_bit, rx_valid, restart);
   assign rx_bit = pin[0], rx_valid = rx_mid, restart = ~pin[1];
endmodule
