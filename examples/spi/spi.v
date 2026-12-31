// SPI controller for modes 0 to 3.
// tag[1] = CPOL, tag[0] = CPHA (so tag[1:0] == SPI mode 0..3).
// line[0] = SCK, line[1] = MOSI. pin[0] = MISO (read via pin_q[0]).
// Sample strobe is delayed 3 clocks after tx_end so pin_q[0] captures MISO
// one clock before the next launch edge (works down to DIV = 2).
module fabric (
    input clk,
    input rst_n,
    input tx_bit,
    input tx_end,
    input tx_half,
    input tx_act,
    input [3:0] tag,
    input [1:0] pin_q,
    output reg [1:0] line,
    output rx_bit,
    output reg rx_valid
);
    reg [2:0] d;
    assign rx_bit = pin_q[0];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            line <= 2'b00;
            d <= 3'b000;
            rx_valid <= 1'b0;
        end else begin
            line[0] <= tag[1] ^ (tx_act & (tx_half ~^ tag[0]));
            line[1] <= tx_bit;
            d <= {d[1:0], tx_end};
            rx_valid <= d[2];
        end
endmodule
