// Tap in the MISO wire between an SPI controller and its flash, modes 0 and 3.
// pin 0 = clock, 1 = MOSI, 2 = select, 3 = MISO of the flash. Line 0 = MISO to the controller, line 1 = its enable.
//
// Every byte on the wire takes one bit F and eight data bits from the transmitter. F = 1: the controller gets the data bits.
// F = 0, or nothing to send: it gets the flash. So a thread that does nothing leaves the wire transparent.
//
// The first byte after the address is the hard one: its last address bit comes one clock before its first data bit. So with
// tag[0] = 1 the word carries two bytes with their bits interleaved, the one of the even address first, and A0 picks one here.
//
// The select and the clock may move in the same clock of the chip, at the start and at the end. So nothing waits for the select to
// fall, and the last bit counts when the select is already high: restart comes one clock later then. That is so for the last four
// bits of a byte, where q[2] = 1. After that q is 0, and the clock of other parts on the bus does nothing here.
// ev[0]: a bit was sampled. ev[1]: the select rose.
// Use DIV = 1, 4 bits per received word, MSB first. Enable FABEN, TXEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input [3:0] tag,
    output [1:0] line, output rx_bit, output rx_valid, output tx_stall, output restart, output [1:0] ev);

    wire sck = pin[0], mosi = pin[1], cs = pin[2], miso = pin[3];
    wire two = tag[0];

    // Bits of the byte sampled so far. q[2] = 0 from the last bit of a byte to the middle of the next one.
    wire [3:0] q;
    wire last;
    wire sample = sck & ~pin_q[0] & (~cs | q[2]);
    fabric_counter #(.LIMIT(7)) bits (.clk(clk), .rst_n(rst_n), .en(sample), .clr(cs), .q(q), .tc(last));

    reg flag;       // the transmitter shows F, not a data bit
    reg mine;       // it shows the bit of the byte that A0 picked
    reg taken;      // the data bit of this low half of the clock is on the wire
    reg level;      // that bit
    reg patch;      // F of the byte that comes
    reg own;        // F of the byte on the wire. It follows the clock edge one clock late: with own_now here it needs 17 LUTs

    wire want  = flag ? ~q[2] : ~sck & ~taken;
    wire step  = mine ? want : ~(flag & q[2]);
    wire run   = two & tx_act & ~(flag & q[2]);
    wire start = two ? (q[2] ? ~mosi : mine) : 1'b1;
    wire edge_f = ~tx_act | (taken & last);
    wire bit_now = (sck | taken) ? level : tx_bit;
    wire own_now = (sck | q[2]) ? own : patch;

    assign line = {~cs, own ? bit_now : miso};
    assign rx_bit = pin_q[1];           // the level before the edge. It costs no LUT
    assign rx_valid = sample;
    assign tx_stall = ~step;
    assign restart = cs & ~sample;
    assign ev = {cs, sample};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            flag <= 0; mine <= 0; taken <= 0; level <= 0; patch <= 0; own <= 0;
        end else begin
            flag  <= edge_f | (flag & ~(want & mine));
            mine  <= run ? ~(mine & want) : start;
            taken <= ~sck & (taken | (~flag & mine));
            level <= bit_now;
            patch <= flag ? tx_act & tx_bit : patch;
            own   <= own_now;
        end
endmodule
