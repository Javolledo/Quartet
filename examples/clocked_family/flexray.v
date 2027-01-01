// A FlexRay channel. pin 0 = the bus as it is heard, line 0 = what is sent, 1 when nothing is.
// Receive: a fall starts the transmit start sequence, the first 1 is the frame start sequence, and then each group of
// ten bits is the byte start sequence 1 0 and a byte: the byte goes to the line unit and to its CRC. A group that
// starts with 0 is the frame end sequence, ev[0]. The bit timer is set again at every fall.
// Use DIV = clocks of a bit, MID = half, MSB first, 8 bits received. Enable FABEN, TXEN, RXEN, without ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_mid,
    output [0:0] line, output rx_bit, output rx_valid, output restart, output [1:0] ev, output crc_bit,
    output crc_valid);

    wire fall = ~pin[0] & pin_q[0];
    wire [3:0] n;                               // the bit of the group of ten

    reg tss, run;

    wire first = n == 4'd0;
    wire stop = run & rx_mid & first & ~pin[0];

    assign line[0] = ~tx_act | tx_bit;
    assign restart = fall;
    assign rx_bit = pin[0];
    assign rx_valid = run & rx_mid & (n[3] | n[2] | n[1]);
    assign crc_bit = pin[0];
    assign crc_valid = rx_valid;
    assign ev = {1'b0, stop};

    fabric_counter #(.LIMIT(9)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~run), .q(n), .tc());

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            tss <= 0;
            run <= 0;
        end else begin
            tss <= ~run & ~tx_act & (fall | (tss & ~(rx_mid & pin[0])));
            run <= (tss & rx_mid & pin[0]) | (run & ~stop);
        end
endmodule
