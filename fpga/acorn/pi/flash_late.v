// SPI controller, mode 0, for a memory behind registers and long wires: examples/spi/spi.v with the moment of the
// sample as a setting. tag[1:0] = clocks of the chip that the sample comes later than there, 0 to 2.
// line[0] = SCK, line[1] = MOSI. pin[0] = MISO.
// On the Acorn a clock edge reaches the flash one clock later than on the chip alone, and the way back takes up to
// 25 ns more. With 1, MISO is taken DIV - 1 clocks after the falling edge that launched it, with 2 DIV clocks after it.
// card_flash.py chooses: at 30 MHz 1 is always enough, at 60 MHz DIV = 2 needs 2.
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
    reg [4:0] d;
    assign rx_bit = pin_q[0];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            line <= 2'b00;
            d <= 5'b00000;
            rx_valid <= 1'b0;
        end else begin
            line[0] <= tx_act & ~tx_half;
            line[1] <= tx_bit;
            d <= {d[3:0], tx_end};
            rx_valid <= tag[1] ? d[4] : tag[0] ? d[3] : d[2];
        end
endmodule
