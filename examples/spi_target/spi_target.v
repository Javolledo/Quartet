// Fast SPI target for modes 0 to 3 (tag[1] = CPOL, tag[0] = CPHA).
// pin[0] = SCK, pin[1] = MOSI, pin[2] = CS (active low).
// line[0] = MISO data, line[1] = MISO enable (combinational ~CS for fast SO-Z).
// Cuts byte 0 after 7 bits (q == 6) and raises RXF + EV0 so two threads look up
// even/odd registers in parallel before A0 is sampled; suppresses rx_valid on bit 7 (q == 7)
// so all following bytes are normal 8-bit words.
// Use DIV = 1, CTRL.ALIGN = 1, FABEN, TXEN, RXEN, MSB, RXNB = 7.
module fabric (
    input clk,
    input rst_n,
    input [3:0] pin,
    input tx_bit,
    input [3:0] tag,
    input [1:0] pin_q,
    output [1:0] line,
    output rx_bit,
    output rx_valid,
    output tx_stall,
    output restart,
    output rx_cut,
    output [1:0] ev
);
    wire now = pin[0] ^ tag[1];
    wire prev = pin_q[0] ^ tag[1];
    wire lead = now & ~prev;
    wire trail = ~now & prev;
    wire sample = tag[0] ? trail : lead;
    wire launch = tag[0] ? lead : trail;
    wire active_sample = ~pin[2] & sample;

    wire [3:0] q;
    wire tc;
    fabric_counter #(.LIMIT(8), .SAT(1)) cnt (
        .clk(clk), .rst_n(rst_n), .en(sample), .clr(pin[2]), .q(q), .tc(tc)
    );

    wire at6 = ~tc & q[2] & q[1] & ~q[0];
    wire at7 = ~tc & q[2] & q[1] & q[0];

    reg m;
    assign rx_bit = pin[1];
    assign rx_valid = active_sample & ~at7;
    assign rx_cut = active_sample & at6;
    assign tx_stall = ~sample | pin[2] | ~tc;
    assign restart = pin[2];
    assign ev = {pin[2] & (at7 | tc), active_sample & at7};
    assign line[1] = ~pin[2];
    assign line[0] = launch ? tx_bit : m;

    always @(posedge clk or negedge rst_n)
        if (!rst_n)
            m <= 1'b0;
        else if (pin[2])
            m <= 1'b0;
        else if (launch)
            m <= tx_bit;
endmodule
