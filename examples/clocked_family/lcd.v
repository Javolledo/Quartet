// The inputs of a display ST7735: pin 0 = SCL, 1 = CSX (low: selected), 2 = SDA, 3 = D/CX. Words of 9 bits: the byte,
// and after it D/CX as it was at the last bit, which the display also takes there. ev[0]: CSX rose.
// Use DIV = 1, MSB first, words of 9 bits. Enable FABEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input rx_last,
    output rx_bit, output rx_valid, output restart);

    wire rise = pin[0] & ~pin_q[0] & ~pin[1];

    reg dc;

    assign rx_bit = rx_last ? dc : pin[2];
    assign rx_valid = rise | rx_last;               // the ninth bit comes by itself, one clock after the eighth
    assign restart = pin[1] & ~pin_q[1];

    always @(posedge clk or negedge rst_n)
        if (!rst_n)
            dc <= 0;
        else
            dc <= rise ? pin[3] : dc;
endmodule
