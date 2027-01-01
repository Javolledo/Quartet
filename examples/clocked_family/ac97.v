// The controller of an AC'97 link: BIT_CLK comes from the codec at 12.288 MHz. pin 0 = BIT_CLK, 1 = SDATA_IN.
// Line 0 = SDATA_OUT, line 1 = SYNC. Both move just after the fall of BIT_CLK is seen, so the codec reads them at the
// next fall; SDATA_IN is taken from the last sample with BIT_CLK high. SYNC takes tag[0] of the word at its last
// bit: a word with tag 1 raises it one bit before the next word begins.
// Use DIV = 1, 16-bit words, MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act,
    input [3:0] tag, output [1:0] line, output rx_bit, output rx_valid, output tx_stall);

    wire fall = ~pin[0] & pin_q[0];
    wire go = fall & tx_act;

    reg sd_out, sync, run;
    reg [3:0] n;                                    // the bit of the word

    assign line[0] = go ? tx_bit : sd_out;
    assign line[1] = go & (n == 4'd15) ? tag[0] : sync;
    assign tx_stall = ~go;
    assign rx_bit = pin_q[1];
    assign rx_valid = fall & run;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            sd_out <= 0;
            sync <= 0;
            run <= 0;
            n <= 0;
        end else begin
            sd_out <= line[0];
            sync <= line[1];
            run <= run | go;
            if (go) n <= n + 4'd1;
        end
endmodule
