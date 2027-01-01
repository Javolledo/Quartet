// The station (STA): makes MDC and sends one bit for each of its periods.
// pin[0] = MDIO. Line 0 = MDIO, line 1 = its enable, line 2 = MDC. A bit starts with MDC low, and MDC rises at MID.
// tag[0]: the station drives MDIO. tag[1]: the bit also goes to the receiver.
//
// A PHY changes MDIO from 0 to 300 ns after MDC rises, so the level that counts is the one just before the next rise. The
// receiver takes that of the clock edge before the one that moves MDC.
module fabric (
    input clk, input rst_n, input tx_bit, input tx_half, input tx_act, input [1:0] tag, input [1:0] pin_q,
    output [2:0] line, output rx_bit, output rx_valid);

    wire high = tx_act & ~tx_half;
    reg low_q;                  // MDC was low one clock ago, in a bit
    reg take;                   // the clock after the one that raises MDC

    assign line = {high, tx_act & tag[0], tx_bit};
    assign rx_bit = pin_q[0];
    assign rx_valid = take;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            low_q <= 0; take <= 0;
        end else begin
            low_q <= tx_act & tx_half;
            take <= low_q & high & tag[1];
        end
endmodule
