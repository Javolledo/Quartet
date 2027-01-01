// cJTAG device, the two wires (IEEE 1149.7, OScan1). tap.v, in the other line unit, is the TAP behind them.
// pin 0 = TCKC, 1 = TMSC, 2 = line 2 of tap.v: "in Shift" while TCK is high, TDO while it is low.
// Line 0 = TMSC, line 1 = its enable, line 2 = TCK of tap.v, line 3 = its TDI until TCK rises and its TMS from then on.
//
// Edges of TMSC while TCKC is high are an escape: 4 or 5 deselect, 6 or 7 select, 8 or more reset. Fewer are nothing.
// After a selection the next 12 bits go to the receiver, for the thread. With the last one the packets begin. If they
// were not the right ones the thread sets tag[0], and the chip is offline again before the first packet has ended.
// A packet has three clocks of TCKC: nTDI, TMS, and TDO, which the chip drives only in Shift and only while TCKC is low.
// ev[0]: an escape. ev[1]: selected. Enable FABEN, TXEN, RXEN, ALIGN. RXNB = 11, LSB first.
module fabric (
    input clk, input rst_n, input [2:0] pin, input [1:0] pin_q, input rx_last, input [3:0] tag,
    output [3:0] line, output rx_bit, output rx_valid, output restart, output [1:0] ev);

    reg select, online, second, third, last, before, shift;
    wire [3:0] edges;
    wire full;
    wire rise = pin[0] & ~pin_q[0];
    wire escape = ~pin[0] & pin_q[0] & (edges[2] | edges[3]);
    wire code = select & ~online & rise;
    wire start = code & rx_last;

    fabric_counter #(.LIMIT(15), .SAT(1)) u_edges (.clk(clk), .rst_n(rst_n), .clr(~pin_q[0]), .q(edges), .tc(full),
                                                   .en(pin[0] & pin_q[0] & (pin[1] ^ pin_q[1])));

    // After an escape TCK rises once more, with TMS = 0: the TAP stays in Run-Test/Idle and in Pause, and never goes to Update.
    assign line = {online & (third ^ before), ~second, online & third & shift & ~pin[0], pin[2]};
    assign rx_bit = pin_q[1];                   // TMSC one clock before the edge is seen
    assign rx_valid = code;
    assign restart = escape;
    assign ev = {select, escape};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            select <= 0; online <= 0; second <= 0; third <= 0; last <= 0; before <= 0; shift <= 0;
        end else begin
            select <= escape ? edges[1] & ~edges[3] : select;
            online <= ~escape & ~tag[0] & (online | start);
            if (rise) begin
                second <= online & ~third;      // it has had nTDI
                third <= online & second & ~third;
                last <= pin_q[1];
                before <= last;                 // nTDI until the third edge, and then TMS
                if (!second) shift <= pin[2];
            end
        end
endmodule
