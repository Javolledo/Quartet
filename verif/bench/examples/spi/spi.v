// SPI controller, mode 0. Line 0 is the data, line 1 the clock.
// The answer is sampled two clocks after the rising edge is asked for, also in the last bit: that is what the pads take.
module fabric(input clk, rst_n, tx_act, tx_half, tx_bit, input [0:0] pin,
              output [1:0] line, output rx_bit, rx_valid);
    reg [1:0] sample;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) sample <= 0;
        else sample <= {sample[0], tx_act && tx_half};
    assign line = {tx_act && !tx_half, tx_bit};
    assign rx_valid = sample[1] && !sample[0];
    assign rx_bit = pin[0];
endmodule
