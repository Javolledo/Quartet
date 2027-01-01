// Full-duplex I2S controller (UM11732) with fractional-N SCK divider.
// pin 0 = SD_IN. Line 0 = SCK, line 1 = WS (0 = left, 1 = right), line 2 = SD_OUT.
//
// With TXSYNC = 1 and MID = 0, each SCK period takes two receive-timer halves (half = 0
// low, half = 1 high) of DIV clocks each. Asserting restart while rc == 0 (rx_mid) adds
// one clock to that half-period (jitter = 1 chip clock = 16.7 ns peak-to-peak).
// TXC.tag[0] = WS (0 = left, 1 = right).
// TXC.tag[1] = stretch every HIGH half by +1 clock (for odd base periods 2*DIV + 1).
// TXC.tag[3:2] = LOW-half stretches per 16-bit word: 00 -> 0, 01 -> 4, 10 -> 8, 11 -> 16.
// Use DIV = floor(chip_hz / sck_hz) / 2, MID = 0, 16-bit words, MSB first.
// Enable FABEN, TXEN, RXEN, TXSYNC.
module fabric (
    input clk, input rst_n, input [3:0] pin,
    input tx_bit, input tx_end, input rx_mid, input tx_act, input [3:0] tag,
    output [2:0] line, output rx_bit, output rx_valid, output tx_stall, output restart);

    reg half;
    reg done;
    reg sd_d;
    reg sck_q;
    reg sck_rise_q;
    reg rx_started;

    wire [3:0] q;
    fabric_counter #(.LIMIT(3)) u_q (
        .clk(clk), .rst_n(rst_n), .en(tx_end & half), .clr(1'b0), .q(q), .tc()
    );

    wire stretch_lo = (tag[3:2] == 2'b01) ? (~q[1] & ~q[0]) :
                      (tag[3:2] == 2'b10) ? ~q[0] : tag[3];
    wire stretch = half ? tag[1] : stretch_lo;

    wire sck = tx_act & half;
    wire ws  = tx_act ? tag[0] : 1'b1;

    assign line     = {sd_d, ws, sck};
    assign rx_bit   = pin[0];
    assign rx_valid = rx_started & sck_rise_q;
    assign tx_stall = ~half;
    assign restart  = rx_mid & tx_act & stretch & ~done;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            half       <= 0;
            done       <= 0;
            sd_d       <= 0;
            sck_q      <= 0;
            sck_rise_q <= 0;
            rx_started <= 0;
        end else begin
            done       <= restart;
            sck_q      <= sck;
            sck_rise_q <= sck & ~sck_q;
            if (tx_end) begin
                half <= ~half;
                if (half) begin
                    sd_d       <= tx_bit;
                    rx_started <= 1;
                end
            end
        end
endmodule
