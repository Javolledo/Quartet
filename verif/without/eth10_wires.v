// The eFPGA as wires: no gate and no flip-flop. Pin 0 = RX. The CRC register gets a sample in every clock, and its thread reads them there.
module fabric(input [0:0] pin, input rx_mid, output rx_bit, rx_valid, crc_bit, crc_valid);
   assign rx_bit = pin[0], rx_valid = rx_mid, crc_bit = pin[0], crc_valid = 1'b1;
endmodule
