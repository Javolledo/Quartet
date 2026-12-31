module fabric(
    input clk, input [3:0] pin, input tx_bit, tx_end, tx_half, tx_act,
    input rx_mid, rx_end, crc_msb, rx_hunt, rx_last, input [3:0] tag,
    output [3:0] line, output rx_bit, rx_valid, tx_stall, restart,
    output [1:0] ev, output crc_bit, crc_valid, rx_cut
);
    reg [2:0] history;
    always @(posedge clk) history <= {history[1:0], pin[0]};
    assign line = {history, pin[0]};
    assign ev = history[2:1];
    assign {rx_bit, rx_valid, tx_stall, restart, crc_bit, crc_valid, rx_cut} = 0;
endmodule
