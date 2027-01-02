// SPI target for modes 0 and 3: both sample at the rising edge of SCK and launch at the falling one.
// pin 0 = SCK, 1 = MOSI, 2 = select. Line 0 = MISO, line 1 = its enable.
//
// The last address bit, A0, comes half a clock before the first data bit. That is too late for a thread. So the thread
// queues the two candidates when it has A1, in one word with their bits interleaved, the even register first. The
// transmitter waits at the first bit. A0 says here which bit of every pair goes to the wire, for the whole transfer.
//
// Received words: R/W, MS and A5..A1, then A0, all inverted, and then 16 bits per byte: a 0 before every data bit, which is
// the form that the interleaved words need. The CRC register, with the polynomial x^16, keeps the last data bits as they came.
// ev[0]: a bit was sampled. ev[1]: the select rose.
// Use DIV = 1, 16 bits per received word, MSB first. Enable FABEN, TXEN, RXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input crc_msb,
    output [1:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall, output restart,
    output crc_bit, output crc_valid, output [1:0] ev);

    wire sck = pin[0], mosi = pin[1], cs = pin[2];
    wire sample = ~cs & sck & ~pin_q[0];        // the clock for other devices does not count
    wire q7 = &q[2:0];

    // Bits of the first byte sampled so far. It stays at 8, and then data is 1.
    wire [3:0] q;
    wire data;
    fabric_counter #(.LIMIT(8), .SAT(1)) bits (.clk(clk), .rst_n(rst_n), .en(sample), .clr(cs), .q(q), .tc(data));

    reg mine;       // the transmitter shows a bit of the register that A0 picked
    reg taken;      // the bit of this low half of SCK is on the wire
    reg level;      // that bit

    // A word that comes after the falling edge still goes out, late, in the same low half.
    wire take = ~sck & ~taken & mine & tx_act;
    wire keep = data ? mine | tx_act : ~mosi;
    wire level_now = ~cs & (take ? tx_bit : level);

    assign line = {~cs, level_now};
    // A word that the thread queued after the end of a transfer has to go: it does in the first seven bits of the next one.
    assign tx_stall = ~(take | (data ? ~mine : ~q7));
    assign rx_bit = data ? mosi & sck : ~mosi;
    assign rx_valid = sck ? ~pin_q[0] : pin_q[0] & data;
    assign rx_cut = sample & q[2] & q[1];
    assign crc_bit = mosi ^ crc_msb;            // cancels the feedback: a plain shift register
    assign crc_valid = sample & data;           // so the last byte stays there during the command of the next select
    assign restart = cs;        // a last bit in this same clock is lost: the sensor asks for 20 ns from SCK to the select
    assign ev = {cs, sample};

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            mine <= 0; taken <= 0; level <= 0;
        end else begin
            mine  <= keep & ~take;
            taken <= ~data | take | (taken & ~pin_q[0]);    // SCK may be high for one clock only
            level <= level_now;
        end
endmodule
