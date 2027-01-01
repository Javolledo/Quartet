// JTAG target: the 16 states of IEEE 1149.1 and the pins. pin 0 = TCK, 1 = TDI, 2 = TMS. Line 0 = TDO, line 1 = its enable.
//
// The CRC register is the shift register of the selected instruction or data register. With the polynomial 1 << (32 - n)
// and the feedback cancelled, a bit that enters comes out after n shifts, n from 1 to 32. CRCH and CRCL show what it
// holds, the first bit on top. SEED is what Capture loads, and the thread loads it before, with a write to CRCL.
// A register of 33 to 64 bits has 32 more in front: the receiver, the thread and the transmitter. While the transmitter
// has a word, its bits enter the CRC register instead of TDI.
//
// The codes of the states are those of the example of the standard, inverted: zero is Test-Logic-Reset, so that turning
// FABEN off resets the TAP.
// Line 3, for the thread: the TAP is in Test-Logic-Reset, Run-Test/Idle or Select-DR, where a new value can be loaded.
// (It is also 1 in the instruction column, where the thread does not ask.)
// ev[0]: Select-IR or Exit1-IR. ev[1]: Update-DR, Update-IR or Test-Logic-Reset.
// Use DIV = 1, LSB first. Enable FABEN, TXEN, ALIGN.
module fabric (
    input clk, input rst_n, input [3:0] pin, input [1:0] pin_q, input tx_bit, input tx_act, input crc_msb,
    output [3:0] line, output rx_bit, output rx_valid, output rx_cut, output tx_stall, output restart,
    output crc_bit, output crc_valid, output [1:0] ev);

    localparam [3:0] EXIT2_DR = 0, EXIT1_DR = 1, SHIFT_DR = 2, PAUSE_DR = 3, SELECT_IR = 4, UPDATE_DR = 5,
                     CAPTURE_DR = 6, SELECT_DR = 7, EXIT2_IR = 8, EXIT1_IR = 9, SHIFT_IR = 10, PAUSE_IR = 11,
                     IDLE = 12, UPDATE_IR = 13, CAPTURE_IR = 14, RESET = 15;

    reg [3:0] state_n, next;
    reg tdo, drive;
    wire [3:0] state = ~state_n;
    wire tms = pin[2];
    wire rise = pin[0] & ~pin_q[0];
    wire shift = state[2:0] == SHIFT_DR[2:0];           // of both columns
    wire sample = rise & shift;

    always @* case (state)
        RESET:      next = tms ? RESET     : IDLE;
        IDLE:       next = tms ? SELECT_DR : IDLE;
        SELECT_DR:  next = tms ? SELECT_IR : CAPTURE_DR;
        CAPTURE_DR: next = tms ? EXIT1_DR  : SHIFT_DR;
        SHIFT_DR:   next = tms ? EXIT1_DR  : SHIFT_DR;
        EXIT1_DR:   next = tms ? UPDATE_DR : PAUSE_DR;
        PAUSE_DR:   next = tms ? EXIT2_DR  : PAUSE_DR;
        EXIT2_DR:   next = tms ? UPDATE_DR : SHIFT_DR;
        UPDATE_DR:  next = tms ? SELECT_DR : IDLE;
        SELECT_IR:  next = tms ? RESET     : CAPTURE_IR;
        CAPTURE_IR: next = tms ? EXIT1_IR  : SHIFT_IR;
        SHIFT_IR:   next = tms ? EXIT1_IR  : SHIFT_IR;
        EXIT1_IR:   next = tms ? UPDATE_IR : PAUSE_IR;
        PAUSE_IR:   next = tms ? EXIT2_IR  : PAUSE_IR;
        EXIT2_IR:   next = tms ? UPDATE_IR : SHIFT_IR;
        default:    next = tms ? SELECT_DR : IDLE;
    endcase

    assign line = {state[3] | (&state[2:0]), 1'b0, drive, tdo};
    assign ev[0] = state == SELECT_IR | state == EXIT1_IR;
    assign ev[1] = state == UPDATE_DR | state == UPDATE_IR | state == RESET;
    assign restart = ev[0];                             // what the transmitter still has is for no one
    assign rx_cut = ev[1];                              // the last word, with the bits that it has
    assign rx_bit = pin_q[1];                           // TDI one clock before the edge is seen
    assign rx_valid = sample;
    assign tx_stall = ~sample;
    assign crc_bit = crc_msb ^ (tx_act ? tx_bit : pin_q[1]);
    assign crc_valid = sample;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            state_n <= 0; tdo <= 0; drive <= 0;
        end else begin
            if (rise) state_n <= ~next;
            if (!pin[0]) begin                          // from the falling edge on
                tdo <= crc_msb;
                drive <= shift;
            end
        end
endmodule
