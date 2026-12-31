// A line unit that hears itself. tag[0]: through the pin that line 0 drives, sampled in the middle of the bit;
// without it, the bit straight from the transmitter, at its end. tag[1] keeps a word out of the CRC.
module fabric(input tx_act, tx_bit, tx_end, rx_mid, input [0:0] pin, input [3:0] tag,
              output [0:0] line, output rx_bit, rx_valid, crc_bit, crc_valid);
    assign line = tx_bit;
    assign rx_bit = tag[0] ? pin[0] : tx_bit;
    assign rx_valid = tag[0] ? tx_act & rx_mid : tx_end;
    assign crc_bit = rx_bit;
    assign crc_valid = rx_valid & ~tag[1];
endmodule
