module fabric(
    input clk, input [3:0] pin, input tx_bit, tx_end, tx_half, tx_act,
    input rx_mid, rx_end, rx_last, crc_msb, rx_hunt, input [3:0] tag,
    output [3:0] line, output rx_bit, rx_valid, tx_stall, restart,
    output [1:0] ev, output crc_bit, crc_valid, rx_cut
);
    // Mode 0. Sample MISO after the two pad flops, two clocks
    // after requesting the rising edge, including the final bit.
    reg [1:0] sample;
    always @(posedge clk) sample <= {sample[0], tx_act && tx_half};
    assign line = {2'b0, tx_act && !tx_half, tx_bit};
    assign rx_valid = sample[1] && !sample[0];
    assign rx_bit = pin[0];
    assign {tx_stall, restart, ev, crc_bit, crc_valid, rx_cut} = 0;
endmodule
