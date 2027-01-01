// The side of an EEPROM 93C46 next to the pins. pin 0 = SK, 1 = CS (high: selected), 2 = DI.
// Line 0 = DO, line 1 = its enable. Leading zeros are ignored: words of 8 bits begin after the start bit. After the
// address of a READ the line shows a 0, and from the next rise of SK the bits of the queued words, one for each rise.
// While nothing is queued, tag[0] = 1 shows tag[1] as the status (0 busy, 1 ready) until a start bit comes.
// ev[0]: CS fell, both directions drop what they have. Use DIV = 1, MSB first. Enable FABEN, TXEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q,
    input tx_bit, input tx_act, input rx_last, input [3:0] tag,
    output [1:0] line, output rx_bit, output rx_valid, output tx_stall, output restart, output [1:0] ev);

    wire cs = pin[1];
    wire rise = pin[0] & ~pin_q[0] & cs;

    reg on, first, rd, dummy, shown;

    assign line[0] = tx_act ? shown & tx_bit : tag[1] & ~on;
    assign line[1] = cs & (tx_act | dummy | (tag[0] & ~on));
    assign rx_bit = pin[2];
    assign rx_valid = rise & on;
    assign tx_stall = ~(rise & shown);
    assign restart = ~cs & pin_q[1];
    assign ev = {1'b0, restart};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            on <= 0;
            first <= 0;
            rd <= 0;
            dummy <= 0;
            shown <= 0;
        end else begin
            on <= cs & (on | (rise & pin[2]));
            first <= cs & ((rise & pin[2] & ~on) | (first & ~rise));
            rd <= cs & ((rise & first) ? pin[2] : rd);
            dummy <= cs & (dummy | (rise & rx_last & rd));
            shown <= tx_act & (shown | rise);
        end
endmodule
