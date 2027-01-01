// The input of a MAX7219. pin 0 = CLK, 1 = LOAD, 2 = DIN. Each rise of CLK takes a bit, whatever the level of LOAD, and
// the rise of LOAD latches: ev[0].
//
// DIN counts as it was one clock before the rise, because the hold time of the data sheet is 0. The rise of LOAD counts
// one clock late, because it may come together with the last rise of CLK. Use DIV = 1, MSB first, FABEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    output rx_bit, output rx_valid, output restart, output [1:0] ev);

    reg data, low;                          // low: LOAD was low. 0 after reset, so LOAD high at the start is no rise
    always @(posedge clk or negedge rst_n)
        if (!rst_n) {data, low} <= 2'b00;
        else {data, low} <= {pin[2], ~pin_q[1]};

    assign rx_bit = data;
    assign rx_valid = pin[0] & ~pin_q[0];
    assign restart = pin_q[1] & low;
    assign ev = {1'b0, restart};
endmodule
