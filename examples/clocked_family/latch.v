// The inputs of a TLC5620. pin 0 = CLK, 1 = LOAD, 2 = DATA, 3 = LDAC. A bit is taken at each fall of CLK with LOAD
// high, and the thread reads the last ones from the shift register. ev[0]: LOAD fell. ev[1]: LDAC fell. Use DIV = 1,
// MSB first. Enable FABEN, RXEN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    output rx_bit, output rx_valid, output [1:0] ev);

    reg ldac_q;

    assign rx_bit = pin[2];
    assign rx_valid = ~pin[0] & pin_q[0] & pin[1];
    assign ev = {~pin[3] & ldac_q, ~pin[1] & pin_q[1]};

    always @(posedge clk or negedge rst_n)
        if (!rst_n)
            ldac_q <= 0;
        else
            ldac_q <= pin[3];
endmodule
