// cJTAG controller, bit layer: escapes, plain bits, and packets of OScan1 (IEEE 1149.7).
// Line 0 = TMSC, line 1 = its enable, line 2 = TCKC, low in the first part of each bit and high in the second.
// pin[0] = TMSC.
// tag[1:0] = 0: OScan1, the word is TDI and TMS = tag[2]. TDO goes to the receiver.
// tag[1:0] = 2: OScan1, the word is TMS and TDI = 0. Nothing is received.
// tag[1:0] = 1: plain bits, one for each clock of TCKC.
// tag[1:0] = 3: escape. TCKC stays high for the whole word, and each bit that is different is one edge of TMSC.
// tag[3] = 1: after TDO the chip waits one clock more before it drives TMSC again. For a slow device.
// TMSC changes one clock after the falling edge of TCKC, and is free from that edge on for TDO. The level that counts for
// TDO is the one in the clock in which TCKC rises: from then on the device may release the wire.
module fabric (
    input clk, input rst_n, input tx_bit, input tx_end, input tx_half, input tx_act, input [3:0] tag, input [1:0] pin_q,
    output [2:0] line, output rx_bit, output rx_valid, output tx_stall);

    reg tms, tdo;                               // which clock of the packet: none is the one of nTDI
    reg data, tmsc, drive, tckc, half, freed, freed2;
    reg [3:0] sample;
    wire packet = ~tag[0];

    assign line = {tckc, drive, tmsc};
    assign tx_stall = packet & ~tdo;            // three clocks for each bit
    assign rx_bit = pin_q[0];
    assign rx_valid = sample[3];

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            tms <= 0; tdo <= 0; data <= 0; tmsc <= 0; drive <= 0; tckc <= 0; half <= 0; freed <= 0; freed2 <= 0; sample <= 0;
        end else begin
            if (tx_end) begin
                tms <= packet & ~tms & ~tdo;
                tdo <= packet & tms;
            end
            data <= tag[0] ? tx_bit : tms ? (tag[1] ? tx_bit : tag[2]) : (tag[1] | ~tx_bit);
            tmsc <= data;
            freed <= tdo;
            freed2 <= freed;
            drive <= ~tdo & ~freed & ~(tag[3] & freed2);
            tckc <= tx_act & (~tx_half | (tag[0] & tag[1]));
            half <= tx_half & tdo & ~tag[1];
            sample <= {sample[2:0], half & ~tx_half};
        end
endmodule
