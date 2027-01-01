// Full-duplex I2S target (UM11732).
// pin 0 = SCK, 1 = WS (0 = left, 1 = right), 2 = SD_IN. Line 0 = SD_OUT.
//
// Samples WS and SD_IN one chip clock before SCK rises (pin_q[1] and sd_q), so hold
// time is 0 ns (UM11732 Table 3) and setup time is one chip clock plus pad delay.
// TXC.tag[0] carries the channel (0 = left, 1 = right) and tag[1] is 1 for 32-bit slots
// (0 for 16-bit slots). Every WS change realigns both directions: short slots (e.g. 24
// or 31 SCK) cut RX via rx_cut and drain remaining old TX bits at 60 MHz; long slots
// (e.g. 33 SCK) ignore extra RX bits and pad TX with zeros.
// Use DIV = 1, 16-bit words, MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    input tx_bit, input tx_act, input rx_last, input [3:0] tag,
    output [0:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall);

    wire sck = pin[0], ws_pre = pin_q[1], sd_in = pin[2];
    wire rise = sck & ~pin_q[0];

    reg sd_q;
    reg ws_prev;
    reg running;
    reg tx_req;
    reg tx_edge;
    reg sd_out;

    wire ws_edge = rise & (ws_pre ^ ws_prev);
    wire start   = rise & ~ws_pre & ws_prev & tx_act;

    // Count completed 16-bit RX words in the current channel (saturates at 2).
    wire [3:0] rx_w;
    wire rx_two;
    fabric_counter #(.LIMIT(2), .SAT(1)) words (
        .clk(clk), .rst_n(rst_n),
        .en(rise & running & rx_last), .clr(ws_edge),
        .q(rx_w), .tc(rx_two)
    );
    wire rx_done = tag[1] ? rx_two : rx_w[0];

    wire ch_ok  = tx_act & (tag[0] == ws_prev);
    wire launch = tx_req & ch_ok;
    wire drain  = tx_edge & tx_act & ~ch_ok;
    wire sd_now = tx_req ? (ch_ok & tx_bit) : sd_out;

    assign line     = sd_now;
    assign tx_stall = ~(launch | drain);
    assign rx_bit   = sd_q;
    assign rx_valid = rise & running & ~rx_done;
    assign rx_cut   = ws_edge & running & ~rx_done;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            sd_q    <= 0;
            ws_prev <= 0;
            running <= 0;
            tx_req  <= 0;
            tx_edge <= 0;
            sd_out  <= 0;
        end else begin
            sd_q <= sd_in;
            if (rise)
                ws_prev <= ws_pre;
            if (start)
                running <= 1;
            tx_req  <= (rise & running) | start | drain;
            tx_edge <= (ws_edge & running) | drain;
            sd_out  <= sd_now;
        end
endmodule
