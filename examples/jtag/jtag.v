// JTAG controller (IEEE 1149.1).
// line[0] = TCK, line[1] = TMS, line[2] = TDI. pin[0] = TDO (read via pin_q[0]).
// tag[0] = 1: shift word onto TMS (TDI = 0, no RX).
// tag[0] = 0: shift word onto TDI, TMS = tag[1], capture TDO into RX.
// Sample strobe is delayed 3 clocks after tx_end so pin_q[0] captures TDO
// after the TAP's falling-edge launch and before the next falling edge (DIV >= 4).
module fabric (
    input clk,
    input rst_n,
    input tx_bit,
    input tx_end,
    input tx_half,
    input tx_act,
    input [3:0] tag,
    input [1:0] pin_q,
    output reg [2:0] line,
    output rx_bit,
    output reg rx_valid
);
    reg [2:0] d;
    assign rx_bit = pin_q[0];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            line <= 3'b010;
            d <= 3'b000;
            rx_valid <= 1'b0;
        end else begin
            line[0] <= tx_act & ~tx_half;
            line[1] <= tag[0] ? tx_bit : tag[1];
            line[2] <= tx_bit & ~tag[0];
            d <= {d[1:0], tx_end & ~tag[0]};
            rx_valid <= d[2];
        end
endmodule
