// SPI target for modes 0 to 3 (tag[1] = CPOL, tag[0] = CPHA).
// pin[0] = SCK, pin[1] = MOSI, pin[2] = CS (active low).
// line[0] = MISO data, line[1] = MISO enable (combinational ~CS for fast SO-Z).
// Shifts on the sample edge and launches MISO combinationally on the launch edge.
// Use DIV = 1, CTRL.ALIGN = 1, FABEN, TXEN, RXEN, MSB.
module fabric (
    input clk,
    input rst_n,
    input [3:0] pin,
    input tx_bit,
    input [3:0] tag,
    input [1:0] pin_q,
    output [1:0] line,
    output rx_bit,
    output reg rx_valid,
    output tx_stall,
    output restart,
    output [1:0] ev
);
    wire now = pin[0] ^ tag[1];
    wire prev = pin_q[0] ^ tag[1];
    wire lead = now & ~prev;
    wire trail = ~now & prev;
    wire sample = tag[0] ? trail : lead;
    wire launch = tag[0] ? lead : trail;

    reg m;
    assign rx_bit = pin_q[1];
    assign tx_stall = ~sample | pin[2];
    assign restart = pin[2];
    assign ev = {pin[2], ~pin[2]};
    assign line[1] = ~pin[2];
    assign line[0] = launch ? tx_bit : m;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            m <= 1'b0;
            rx_valid <= 1'b0;
        end else begin
            if (pin[2])
                m <= 1'b0;
            else if (launch)
                m <= tx_bit;
            rx_valid <= ~pin[2] & sample;
        end
endmodule
