// The Maple bus, both directions on two open drain wires. pin 0 = SDCKA (line 0), 1 = SDCKB (line 1).
// A bit travels with one wire as clock and the other as data, in turns: the clock is high in the first half of the bit
// and falls in its middle. tag[0] = 1 is a raw word for the start and end patterns: its bits go to SDCKA if tag[1] is 1
// and to SDCKB if tag[2] is 1, and the other wire stays low. ev[0]: end pattern. ev[1]: start pattern.
// A start is four falls of SDCKB while SDCKA is low, and then SDCKA rises.
// Use DIV = clocks of a bit, MID = half, MSB first, 8 bits received. Enable FABEN, TXEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_end, input tx_half,
    input tx_act, input [3:0] tag, output [1:0] line, output rx_bit, output rx_valid, output restart,
    output [1:0] ev);

    wire fa = ~pin[0] & pin_q[0];
    wire fb = ~pin[1] & pin_q[1];
    wire [3:0] n;                               // falls of SDCKB while SDCKA is low
    wire four = n[2] & ~n[1] & ~n[0];

    reg run, ph, txph;

    wire start = pin[0] & ~pin_q[0] & four & ~tx_act;
    wire stop = run & ph & fa;

    assign rx_bit = ph ? pin[0] : pin[1];
    assign rx_valid = run & (ph ? fb : fa);
    assign restart = start;
    assign ev = {start, stop};
    assign line[0] = ~tx_act | (tag[0] ? tx_bit & tag[1] : (txph ? tx_bit : tx_half));
    assign line[1] = ~tx_act | (tag[0] ? tx_bit & tag[2] : (txph ? tx_half : tx_bit));

    fabric_counter #(.LIMIT(7)) u_n (.clk(clk), .rst_n(rst_n), .en(fb), .clr(pin[0]), .q(n), .tc());

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            run <= 0;
            ph <= 0;
            txph <= 0;
        end else begin
            run <= start | (run & ~stop);
            ph <= ~start & (ph ^ rx_valid);
            txph <= ~tag[0] & (txph ^ tx_end);
        end
endmodule
