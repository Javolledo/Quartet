// A FlexRay channel. pin 0 = the bus as it is heard, line 0 = what is sent, 1 when nothing is.
// The level is the majority of the last five samples, one for each clock. The bit timer starts again at a fall, except
// inside a byte, and never at a rise (standard 2.1A, 3.2.3). `bit_in` is read at rx_mid, one clock after the sample
// that counts: so a fall in that very clock still belongs to the next bit. States: waiting for 11 ones, the count of
// them in n; `head`, after the first 0: zeros, and then one to three ones; `run`: groups of eight bits of data and
// two more, 1 0 if another byte follows and 0 1 at the end of the frame. The thread gets the ten bits. Anything else
// than 1 0 goes back to waiting. What the chip sends does not start a frame. Use DIV = clocks of a bit, MID = half,
// lowest bit first, 10 bits received. Enable FABEN, TXEN, RXEN, without ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input rx_mid,
    output [0:0] line, output rx_bit, output rx_valid, output restart, output crc_bit, output crc_valid);

    reg [2:0] old;                              // the samples before pin_q
    reg bus, bit_in;
    reg last;                                   // the bit before
    reg head, run;
    wire [3:0] n;                               // run: the bit of the group. Else: ones in a row, 11 at most
    wire idle;

    wire two = (pin_q[0] & old[0]) | (pin_q[0] & old[1]) | (pin_q[0] & old[2]) | (old[0] & old[1])
               | (old[0] & old[2]) | (old[1] & old[2]);
    wire three = (pin_q[0] & old[0] & old[1]) | (pin_q[0] & old[0] & old[2]) | (pin_q[0] & old[1] & old[2])
                 | (old[0] & old[1] & old[2]);
    wire clr = run ? n[3] & n[0] : ~bit_in;     // the tenth bit, or a 0
    wire go = bit_in ? n[1] & n[0] : last;      // 1 0. In `head` with a 1: it is the fourth

    assign line[0] = ~tx_act | tx_bit;
    assign restart = bit_in & ~bus & (~run | clr);
    assign rx_bit = bit_in;
    assign rx_valid = run & rx_mid;
    assign crc_bit = bit_in;
    assign crc_valid = run & rx_mid & ~n[3];

    fabric_counter #(.LIMIT(11), .SAT(1), .CLR_EN(1)) u_n (.clk(clk), .rst_n(rst_n), .en(rx_mid), .clr(clr), .q(n),
                                                            .tc(idle));

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            old <= 0;
            bus <= 0;
            bit_in <= 0;
        end else begin
            old <= {old[1:0], pin_q[0]};
            bus <= pin[0] ? two : three;
            bit_in <= bus;
        end

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            last <= 0;
            head <= 0;
            run <= 0;
        end else if (rx_mid) begin
            last <= bit_in & ~tx_act;
            head <= (head & ~go) | (idle & ~bit_in);
            run <= run ? ~clr | go : head & clr & go;
        end
endmodule
