// A FlexRay channel. pin 0 = the bus as it is heard, line 0 = what is sent, 1 when nothing is.
// Receive: the level is the majority of the last five samples, one for each clock. A pulse of two clocks is not seen,
// but next to an edge it moves the edge. After a low level the first 1 is the frame start sequence, and then each group
// of ten bits is the byte start sequence 1 0 and a byte: the byte goes to the line unit and to its CRC. A group that
// starts with 0 is the frame end sequence, ev[0]; one that starts with 1 1 is an error, or the idle bus after something
// that was no frame, ev[1].
// The bit timer is set again at every edge, so the start sequence can have any length.
// Use DIV = clocks of a bit, MID = half less one, MSB first, 8 bits received. Enable FABEN, TXEN, RXEN, without ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_mid,
    output [0:0] line, output rx_bit, output rx_valid, output restart, output [1:0] ev, output crc_bit,
    output crc_valid);

    reg [2:0] old;                              // the samples before pin_q
    reg bus, bus_q;
    reg low, run;                               // these look at bus_q: a timer that is set again in the middle of a bit
                                                // would give the first 1 twice
    wire [3:0] n;                               // the bit of the group of ten

    wire two = (pin_q[0] & old[0]) | (pin_q[0] & old[1]) | (pin_q[0] & old[2]) | (old[0] & old[1])
               | (old[0] & old[2]) | (old[1] & old[2]);
    wire three = (pin_q[0] & old[0] & old[1]) | (pin_q[0] & old[0] & old[2]) | (pin_q[0] & old[1] & old[2])
                 | (old[0] & old[1] & old[2]);
    wire head = ~n[3] & ~n[2] & ~n[1];
    wire turn = rx_mid & (run ? bus_q == n[0] : bus_q);         // the 1 that starts, or a head that is not 1 0

    assign line[0] = ~tx_act | tx_bit;
    assign restart = bus ^ bus_q;
    assign rx_bit = bus;
    assign rx_valid = run & rx_mid & ~head;
    assign crc_bit = bus;
    assign crc_valid = rx_valid;
    assign ev = {run & head & turn & bus_q, run & head & turn & ~bus_q};

    fabric_counter #(.LIMIT(9)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(~run), .q(n), .tc());

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            old <= 0;
            bus <= 0;
            bus_q <= 0;
            low <= 0;
            run <= 0;
        end else begin
            old <= {old[1:0], pin_q[0]};
            bus <= pin[0] ? two : three;
            bus_q <= bus;
            low <= ~tx_act & (~bus_q | (low & ~rx_mid));
            run <= run ? ~(head & turn) : low & turn;
        end
endmodule
