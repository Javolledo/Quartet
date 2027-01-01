// SD card: one line, CMD or DAT0, with the CLK of the host. Use DIV = 1, MSB first.
// pin 0 = CLK, pin 1 = the line. Line 2 = the line, line 3 = its enable (neighbour).
// Samples at the rising edge of CLK, launches at the falling one: 2 to 3 clocks of the chip after it.
// The receiver waits for a start bit, which it does not give to the thread. HUNT = 1 with RXEN = 0 makes it forget.
// tag[0] = 1: this word goes to the wire, else the line stays free while its bits pass. tag[1] = 1: it is not for the CRC.
// ev[0]: start bit received. ev[1]: each rising edge of CLK.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_hunt,
    input [3:0] tag, output [3:0] line, output rx_bit, output rx_valid, output tx_stall, output [1:0] ev,
    output crc_bit, output crc_valid);

    reg run, level, drive;
    wire rise = pin[0] & ~pin_q[0];
    wire fall = ~pin[0] & pin_q[0];
    wire level_now = fall ? tx_bit : level;
    wire drive_now = fall ? tx_act & tag[0] : drive;

    assign line = {drive_now, level_now, 2'b00};
    assign tx_stall = ~fall;
    assign rx_bit = pin[1];
    assign rx_valid = rise & run;
    assign crc_bit = tx_act ? tx_bit : pin[1];
    assign crc_valid = tx_act ? fall & ~tag[1] : rise & run;
    assign ev = {rise, run};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            run <= 0; level <= 0; drive <= 0;
        end else begin
            run   <= ~tx_act & ~rx_hunt & (run | (rise & ~pin[1]));
            level <= level_now;
            drive <= drive_now;
        end
endmodule
