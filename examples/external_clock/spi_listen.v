// SPI listen, for a clock up to 25 MHz. It looks at SCK in every clock of the chip, so no half of SCK may be shorter than that.
// pin 0 = SCK, 1 = MISO, 2 = MOSI, 3 = select. Both lines are read in the first clock in which SCK is high. MISO goes to the word in
// that clock and MOSI in the next one. After the select, the bits of a byte that is not whole are dropped. Use ALIGN.
// EV0: the select has risen. Line 3: a transfer goes on.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    output [3:0] line, output rx_bit, output rx_valid, output restart, output [0:0] ev);

    reg high, was_high, second, mosi;
    wire rise = pin[0] & ~pin_q[0] & ~high;       // the select can rise in the clock of the last edge

    assign rx_bit   = second ? mosi : pin[1];
    assign rx_valid = rise | second;
    assign restart  = high & ~was_high;         // two clocks after the last edge: its word is whole
    assign ev       = was_high;
    assign line     = {~was_high, 3'b000};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            high     <= 0;
            was_high <= 0;
            second   <= 0;
            mosi     <= 0;
        end else begin
            high     <= pin[3];
            was_high <= high;
            second   <= rise;
            mosi     <= pin[2];
        end
endmodule
