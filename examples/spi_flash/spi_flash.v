// SPI boot-flash target for modes 0 and 3 (tag[1] = CPOL, tag[0] = CPHA).
// Free-running mod-8 bit counter (q = 0..7, tc = (q == 7)) tracks byte boundaries.
// Setting tag[2] = 1 arms one byte of hold/cut (until done7 latches on tc):
//   - for 03h (armed during byte 2): cuts RX at q == 6 (1-bit-early address),
//     suppresses rx_valid at q == 7, and holds tx_stall until q == 7 finishes;
//   - for 0Bh (armed after byte 3): holds pre-loaded TX data during the 8 dummy clocks
//     until the dummy byte finishes (q == 7), then streams 16-bit words without a gap.
// pin[0] = SCK, pin[1] = MOSI, pin[2] = CS (active low).
// line[0] = MISO data, line[1] = MISO enable (combinational ~CS for fast SO-Z).
// Use DIV = 1, CTRL.ALIGN = 1, FABEN, TXEN, RXEN, MSB, RXNB = 7.
module fabric (
    input clk,
    input rst_n,
    input [3:0] pin,
    input tx_bit,
    input tx_act,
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
    fabric_counter #(.LIMIT(7), .SAT(0)) cnt (
        .clk(clk), .rst_n(rst_n), .en(sample), .clr(pin[2]), .q(q), .tc(tc)
    );

    reg m, done7;
    wire arm = tag[2] & ~done7;
    wire at6 = arm & q[2] & q[1] & ~q[0];
    wire at7 = arm & tc;

    assign rx_bit = pin[1];
    assign rx_valid = active_sample & ~at7 & ~tx_act;
    assign rx_cut = active_sample & at6;
    assign tx_stall = ~sample | pin[2] | arm;
    assign restart = pin[2];
    assign ev = {pin[2], ~pin[2]};
    assign line[1] = ~pin[2];
    assign line[0] = launch ? tx_bit : m;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            m <= 1'b0;
            done7 <= 1'b0;
        end else begin
            if (pin[2])
                m <= 1'b0;
            else if (launch)
                m <= tx_bit;
            if (pin[2] | ~tag[2])
                done7 <= 1'b0;
            else if (sample & tc)
                done7 <= 1'b1;
        end
endmodule
