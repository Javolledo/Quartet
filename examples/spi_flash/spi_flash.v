// SPI boot flash for modes 0 and 3: both sample at the rising edge of SCK and launch at the falling one.
// pin 0 = SCK, 1 = MOSI, 2 = select. Line 0 = MISO, line 1 = its enable.
//
// The last address bit, A0, comes half a clock before the first data bit. That is too late for a thread. So the thread
// queues the two candidates when it has A1, in one word with their bits interleaved, the even address first. The last bit
// before the data says here which bit of every pair goes to the wire. It is A0 in 03h, and a 1 in 05h and 9Fh.
//
// tag[0], arm:    the byte on its way is the last one before the data. Its end also ends the received word.
// tag[1], spread: in the data, a 1 is received before every bit: a mask for one byte of an interleaved word.
// ev[0]: six bits of a byte are in, enough to tell the commands that answer at once. Not in the data: there the thread would
//        have to clear it, and it could take away the one of the next command. ev[1]: the select rose.
// Use DIV = 1, MSB first. Enable FABEN, TXEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input [3:0] tag, input tx_bit, input tx_act,
    output [1:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall, output restart,
    output [1:0] ev);

    wire sck = pin[0], mosi = pin[1], cs = pin[2];
    wire arm = tag[0], spread = tag[1];
    wire sample = sck & ~pin_q[0];

    wire [3:0] q;   // bits of this byte sampled so far
    wire tc;        // seven
    fabric_counter #(.LIMIT(7), .SAT(0)) bits (.clk(clk), .rst_n(rst_n), .en(sample), .clr(cs), .q(q), .tc(tc));

    reg run;        // the data
    reg mine;       // the transmitter shows a bit of the byte that the last bit picked
    reg taken;      // the bit of this low half of SCK is on the wire
    reg level;      // that bit

    wire last = sck & ~pin_q[0] & tc & arm;
    // A word that comes after the falling edge still goes out, late, in the same low half.
    wire take = ~sck & ~taken & mine & tx_act;
    wire keep = run ? mine | tx_act : ~mosi;
    wire level_now = ~cs & (take ? tx_bit : level);
    wire six = ~run & q[2] & q[1];
    // What is left in the transmitter goes away outside the data, in the first six bits of each byte.
    wire skip = run ? ~mine : ~six;

    assign line = {~cs, level_now};
    assign tx_stall = ~(take | skip);
    assign rx_bit = mosi | ~sck;
    assign rx_valid = sck ? ~pin_q[0] : pin_q[0] & run & spread;
    assign rx_cut = last;
    assign restart = cs & ~sample;             // the last bit may come in the same clock as the select, and it counts
    assign ev = {cs, six};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            run <= 0; mine <= 0; taken <= 0; level <= 0;
        end else begin
            run   <= ~cs & arm & (run | last);
            mine  <= keep & ~take;
            taken <= ~run | take | (taken & ~pin_q[0]);     // SCK may be high for one clock only
            level <= level_now;
        end
endmodule
