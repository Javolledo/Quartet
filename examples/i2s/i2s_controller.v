// Full-duplex I2S controller (UM11732).
// pin 0 = SD_IN. Line 0 = SCK, line 1 = WS (0 = left, 1 = right), line 2 = SD_OUT.
//
// TXC.tag[0] carries WS for each 16-bit word. SD_OUT is delayed by one SCK (sd_d) so WS
// changes one clock before the MSB. SD_IN is sampled one chip clock after SCK rises
// (matching the pin synchroniser delay), skipping the first bit after startup.
// Use DIV = chip_hz / sck_hz, MID = DIV / 2, 16-bit words, MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin,
    input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag,
    output [2:0] line, output rx_bit, output rx_valid);

    reg sd_d;
    reg sck_q;
    reg sck_rise_q;
    reg rx_started;

    wire sck = tx_act & ~tx_half;
    wire ws  = tx_act ? tag[0] : 1'b1;

    assign line     = {sd_d, ws, sck};
    assign rx_bit   = pin[0];
    assign rx_valid = rx_started & sck_rise_q;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            sd_d       <= 0;
            sck_q      <= 0;
            sck_rise_q <= 0;
            rx_started <= 0;
        end else begin
            sck_q      <= sck;
            sck_rise_q <= sck & ~sck_q;
            if (tx_end) begin
                sd_d       <= tx_bit;
                rx_started <= 1;
            end
        end
endmodule
