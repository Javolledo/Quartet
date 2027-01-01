// I2S receive, for a clock up to 25 MHz. It looks at SCK in every clock of the chip, so no half of SCK may be shorter than that.
// pin 0 = SCK, 1 = WS, 2 = SD. The lines are read in the first clock in which SCK is high, up to 17 ns after the edge, and must not
// move until then. EV0: the next bit begins a left channel.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    output rx_bit, output rx_valid, output rx_cut, output [0:0] ev);

    reg ws, left;
    wire rise = pin[0] & ~pin_q[0];
    wire turn = rise & (pin[1] ^ ws);

    assign rx_bit   = pin[2];
    assign rx_valid = rise;
    assign rx_cut   = turn;
    assign ev       = left;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            ws   <= 0;
            left <= 0;
        end else begin
            left <= turn & ws;
            if (rise)
                ws <= pin[1];
        end
endmodule
