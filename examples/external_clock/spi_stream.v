// SPI device that only sends, for a clock up to 9.6 MHz. It looks at SCK in every clock of the chip.
// pin 0 = SCK, 3 = select. The next bit goes out after the edge that samples the last one: 50 to 67 ns after it at the chip, and
// with the pads it has to come before the next one. EV0: the select has risen. Use DIV = 1.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input [3:0] tag,
    output [3:0] line, output tx_stall, output restart, output [0:0] ev);

    reg high, was_high;

    assign line     = {2'b00, ~pin[3], tx_bit};
    assign tx_stall = ~(pin[0] & ~pin_q[0] & ~pin[3]);
    assign restart  = high & (~was_high | tag[0]);
    assign ev       = was_high;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            high     <= 0;
            was_high <= 0;
        end else begin
            high     <= pin[3];
            was_high <= high;
        end
endmodule
