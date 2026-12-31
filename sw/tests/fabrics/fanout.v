// Three sinks need the same two-level function but share no output tap.
module fabric(input [3:0] pin, input tx_act, output [3:0] line,
              output rx_valid, crc_valid, rx_cut, output [1:0] ev);
    wire a = tx_act & pin[0] & pin[1];
    wire b = pin[2] ^ pin[3];
    assign rx_valid = a & b, crc_valid = rx_valid;
    assign line = {rx_valid, 3'b0};
    assign rx_cut = a & ~b, ev = {rx_cut, 1'b0};
endmodule
