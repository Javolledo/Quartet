// A shift register clocked from outside: SPI target of any word up to 16 bits, and everything that looks like one.
// pin 0 = clock, 1 = select (low: selected), 2 = data in. Line 0 = data out, line 1 = its enable.
//
// The word that the thread queued shows its first bit at once. tag[0] = 0: the next one at each rise of the clock, and
// data in is read at each fall. tag[0] = 1: the other way round. After the word the line has the level of tag[2].
// The end of the selection drops what was not sent. ev[0]: that end. ev[1]: any edge of the clock.
// Use DIV = 1, MSB first. Enable FABEN, TXEN, ALIGN.
module fabric (
    input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input [3:0] tag,
    output [1:0] line, output rx_bit, output rx_valid, output tx_stall, output restart, output [1:0] ev);

    wire clock = pin[0] ^ tag[0], off = pin[1];
    wire moved = pin[0] ^ pin_q[0];

    assign line = {tx_act & ~off, tx_act ? tx_bit : tag[2]};
    assign tx_stall = ~(moved & clock & ~off);
    assign rx_bit = pin[2];
    assign rx_valid = moved & ~clock & ~off;
    assign restart = off & ~pin_q[1];
    assign ev = {moved, restart};
endmodule
