// The PHY, or MMD: follows the MDC of the station. pin[0] = MDC, pin[1] = MDIO. Line 0 = MDIO, line 1 = its enable.
//
// Receiver: MDIO as it was one clock before the rise of MDC was seen, so a station may change it right after the rise.
// While the unit looks for a start (SYNC = 1), it gets a 1 only for the first 0 after 32 ones or more: the preamble.
// 16 ones cannot be in the middle of a frame. So they drop whatever was left of one that was cut (ALIGN), and the thread
// gets EV1.
//
// Transmitter: a bit for each rise of MDC. tag[0] = 0 is the turnaround: only a 0 is driven, and the first bit waits until
// the end of the received word, the register address. tag[0] = 1 is data.
// Use DIV = 1, MSB first. Enable FABEN, TXEN, RXEN, HUNT, ALIGN.
module fabric (
    input clk, input rst_n, input [1:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_last, input rx_hunt,
    input [0:0] tag,
    output [1:0] line, output rx_bit, output rx_valid, output tx_stall, output restart, output [1:0] ev);

    wire now = pin_q[1];
    wire sample = pin[0] & ~pin_q[0];
    wire one = sample & now, zero = sample & ~now;

    wire [3:0] q;
    wire tc;
    fabric_counter #(.LIMIT(15)) ones (.clk(clk), .rst_n(rst_n), .en(one), .clr(zero), .q(q), .tc(tc));

    reg half, half_q;           // 16 ones or more
    reg full;                   // 32
    reg counted;                // the register address has ended: the turnaround goes on with every bit
    wire second = tc & half;

    assign line = {tx_act & (tag[0] | ~tx_bit), tx_bit};
    assign rx_bit = rx_hunt ? full & ~now : now;
    assign rx_valid = sample;
    assign tx_stall = ~(sample & (tag[0] | counted | rx_last));
    assign restart = half & ~half_q;    // one clock late: the 16th one can be the last bit of a good word
    assign ev = {half, 1'b0};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            half <= 0; half_q <= 0; full <= 0; counted <= 0;
        end else begin
            half <= (half | (one & tc)) & ~zero;
            half_q <= half;
            full <= (full | (one & second)) & ~zero;
            counted <= ~tag[0] & (counted | (sample & rx_last));
        end
endmodule
