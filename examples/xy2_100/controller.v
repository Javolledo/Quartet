// Controller of a scan head, XY2-100. Lines: 0 = CLK, 1 = SYNC, 2 = X, 3 = Y. Pins: 0 = X status, 1 = Y status.
//
// The word to send has the bits of both axes in turn, X first. Half a period of CLK is one bit of the timer, and the
// transmitter follows the receive timer (TXSYNC), which never stops. So the last bit still gets its falling edge.
// Before the first word CLK rests low, so that the first bit has its rising edge. After it CLK and SYNC
// rest high. tag[0] marks the last word of a frame, 8 bits: its fourth pair is the parity.
// The head changes its status at the falling edge of CLK. It is read at the end of that period, as late as possible.
// ev[0]: the status ends with this word.
// Use TXSYNC, MID = DIV - 2, MSB first, 16 bits per received word. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [1:0] pin, input tx_bit, input tx_act, input rx_mid, input rx_end, input [0:0] tag,
    output [3:0] line, output rx_bit, output rx_valid, output rx_cut, output [0:0] ev);

    reg started;        // the first pair was on the wires
    reg second;         // the timer is in the bit of Y
    reg high;           // a new pair is on the wires, and CLK is high
    reg low;            // CLK is low
    reg after;          // the half period after that one
    reg x_next, x, y;
    reg latch;          // SYNC, inverted
    reg latch_q;        // the same for the status, which comes half a period later

    wire parity;
    wire [3:0] q;
    fabric_counter #(.LIMIT(3)) pairs (.clk(clk), .rst_n(rst_n), .en(rx_end & second & tag[0]), .clr(1'b0), .q(q), .tc(parity));

    assign line = {y, x, ~latch, started & ~low};
    assign rx_bit = rx_end ? pin[1] : pin[0];
    assign rx_valid = after & (rx_mid | rx_end);
    assign rx_cut = after & rx_end & latch_q;
    assign ev[0] = rx_cut;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            started <= 0; second <= 0; high <= 0; low <= 0; after <= 0; x_next <= 0; x <= 0; y <= 0; latch <= 0; latch_q <= 0;
        end else if (rx_end) begin
            started <= started | second;
            second <= tx_act & ~second;
            high <= second;
            low <= high;
            after <= low;
            x_next <= tx_bit;
            if (second) begin
                x <= x_next;
                y <= tx_bit;
            end
            latch <= second ? parity : latch & high;
            if (high)
                latch_q <= latch;
        end
endmodule
