// Scan head, XY2-100. Pins: 0 = CLK, 1 = SYNC, 2 = X, 3 = Y. Lines: 0 = X status, 1 = Y status.
//
// X is sampled when the falling edge of CLK is seen, Y and the end of the frame one clock later. Both go to the
// receiver in turn, X first. The status takes two bits of the transmitter in the same two clocks. tag[0] marks the
// last word of a status, 8 bits. SYNC has to come with its last bit. If not, the rest of that status is thrown away
// (drain), and the next one waits for a SYNC (wait_sync). Until then the status lines are low.
// ev[0]: the frame ends with this word. Use DIV = 1, MSB first, 16 bits per received word. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input [0:0] tag,
    output [1:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall, output [0:0] ev);

    wire fall = ~pin[0] & pin_q[0];
    reg fall_q;
    reg x, y, wait_sync, drain, tag_q;

    wire last;
    wire [3:0] q;
    fabric_counter #(.LIMIT(7)) bits (.clk(clk), .rst_n(rst_n), .en((fall | fall_q) & tag[0]), .clr(~tag[0]), .q(q), .tc(last));

    wire sync = fall_q & ~pin_q[1];
    wire next_frame = tag_q & ~tag[0];         // the transmitter is at the first bit of a status

    assign line = {y, x};
    assign rx_bit = fall_q ? pin[3] : pin[2];
    assign rx_valid = fall | fall_q;
    assign rx_cut = sync;
    assign ev[0] = sync;
    assign tx_stall = ~(drain ? ~next_frame : (fall | fall_q) & ~wait_sync);

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            fall_q <= 0; x <= 0; y <= 0; wait_sync <= 0; drain <= 0; tag_q <= 0;
        end else begin
            fall_q <= fall;
            tag_q <= tag[0];
            if (fall)
                x <= tx_bit & ~wait_sync;
            if (fall_q) begin
                y <= tx_bit & ~wait_sync;
                wait_sync <= pin_q[1] ? wait_sync | last : drain | (~last & ~wait_sync);
            end
            if (sync & ~wait_sync & ~last)
                drain <= 1;
            else if (next_frame)
                drain <= 0;
        end
endmodule
