// The controller of an SDA2506. Each bit of D takes two bits of the line unit, so that CLK (line 0) is high in the
// middle half of it and D (line 1) is still for a quarter of a period on both sides of each edge of CLK.
// pin 0 = D. It is taken at the end of the bit, a quarter of a period after the fall of CLK.
// Use DIV = half a period of CLK, MID = half of DIV, lowest bit first. Enable FABEN, TXEN, RXEN.
module fabric (
    input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [1:0] pin_q,
    output reg [1:0] line, output rx_bit, output reg rx_valid, output tx_stall);

    reg second;                                 // the second half of the bit

    assign tx_stall = ~second;
    assign rx_bit = pin_q[0];

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            second <= 0;
            line <= 2'b10;
            rx_valid <= 0;
        end else begin
            second <= tx_act & (second ^ tx_end);
            line <= {tx_bit | ~tx_act, tx_act & (second ^ ~tx_half)};
            rx_valid <= tx_end & second;
        end
endmodule
