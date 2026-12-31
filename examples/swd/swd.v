// SWD host bit layer (ADIv5.2).
// line[0] = SWDIO data, line[1] = SWDIO enable (pin matrix neighbour), line[2] = SWCLK.
// pin[0] = SWDIO input (read via pin_q[0]).
// tag[0] = 1: host drives SWDIO (no RX).
// tag[0] = 0, tag[1] = 0: target drives SWDIO, capture RX.
// tag[0] = 0, tag[1] = 1: turnaround (SWDIO released, no RX).
module fabric (
    input clk,
    input rst_n,
    input tx_bit,
    input tx_half,
    input tx_act,
    input [3:0] tag,
    input [1:0] pin_q,
    output reg [2:0] line,
    output rx_bit,
    output reg rx_valid
);
    reg h;
    reg [1:0] d;
    assign rx_bit = pin_q[0];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            line <= 3'b000;
            h <= 1'b0;
            d <= 2'b00;
            rx_valid <= 1'b0;
        end else begin
            line[0] <= tx_bit;
            line[1] <= tx_act & tag[0];
            line[2] <= tx_act & ~tx_half;
            h <= tx_half & tx_act;
            d <= {d[0], h & ~tx_half & ~tag[0] & ~tag[1]};
            rx_valid <= d[1];
        end
endmodule
