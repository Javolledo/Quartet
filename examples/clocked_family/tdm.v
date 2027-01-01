// TDM audio with the bit clock and the frame sync from outside. pin 0 = BCLK, 1 = FSYNC, 2 = SDIN. Line 0 = SDOUT.
// A rise of FSYNC, seen at a rise of BCLK, says that the next bit is the first of channel 0. The two other inputs are
// sampled one clock before BCLK rises, and SDOUT changes after that rise. ev[0]: a frame sync after the first.
// Use DIV = 1, 16-bit words, MSB first. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act,
    output [0:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall, output [1:0] ev);

    wire rise = pin[0] & ~pin_q[0];
    wire fs = pin_q[1];

    reg sd_in, fs_last, run, go, sd_out;

    wire sync = rise & fs & ~fs_last;

    assign line = go ? tx_act & tx_bit : sd_out;
    assign tx_stall = ~go;
    assign rx_bit = sd_in;
    assign rx_valid = rise & run;
    assign rx_cut = sync & run;
    assign ev = {1'b0, sync & run};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            sd_in <= 0;
            fs_last <= 0;
            run <= 0;
            go <= 0;
            sd_out <= 0;
        end else begin
            sd_in <= pin[2];
            fs_last <= rise ? fs : fs_last;
            run <= run | sync;
            go <= rise & (run | sync);
            sd_out <= line[0];
        end
endmodule
