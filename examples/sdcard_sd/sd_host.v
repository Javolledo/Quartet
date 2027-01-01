// SD host: makes CLK, sends and receives CMD. Everything follows the receive bit timer (TXSYNC).
// pin 0 = CMD, pin 1 = DAT0. Line 0 = CLK, line 2 = CMD, line 3 = its enable (neighbour). tag[0] = 1: CLK runs.
// The card samples at the rising edge. Its answer is sampled one clock of the chip before the next falling edge.
// The receiver waits for a start bit, which it does not give to the thread. HUNT = 1 with RXEN = 0 makes it forget.
// ev[0]: start bit on CMD. ev[1]: DAT0 was sampled low after high.
module fabric (
    input clk, input rst_n, input [3:0] pin, input tx_bit, input tx_act, input rx_mid, input rx_end, input rx_hunt,
    input [3:0] tag, output [3:0] line, output rx_bit, output rx_valid, output [1:0] ev);

    reg ck, e1, e2, run, low;

    assign line = {tx_act, tx_bit, 1'b0, ck};
    assign rx_bit = pin[0];
    assign rx_valid = e2 & run;
    assign ev = {low, run};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            ck <= 0; e1 <= 0; e2 <= 0; run <= 0; low <= 0;
        end else begin
            ck  <= rx_mid ? tag[0] : ck & ~rx_end;
            e1  <= rx_end;
            e2  <= e1;
            run <= ~tx_act & ~rx_hunt & (run | (e2 & ~pin[0]));
            low <= e2 ? ~pin[1] : low;
        end
endmodule
