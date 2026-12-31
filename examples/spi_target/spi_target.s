; SPI target implementing the 64-register LIS3DH sensor protocol (modes 0 and 3).
; Data page: [0..63] = registers (0x0F = WHO_AM_I, read-only), [64] = transaction count.
; LU.EV1 = CS rising (deselected), LU.RXF = byte received.

.equ WHO_AM_I_ADDR, 0x0F
.equ EV_RXF, 2
.equ EV_CS_RISE, 8
.equ TXC_XOR, 0            ; nonzero only for negative control

        ldi   r0, 65       ; initial TXC (mode tag + 8 bits)
        own   r0, r0
        ld    r0, [r0]
        li    r1, TXC_XOR
        xor   r0, r1
        st    r0, LU.TXC

idle:   waite LU.RXF
        ; Speculatively push reg[addr] to LU.TXD immediately for minimum turnaround (22-25 clocks).
        ld    r1, LU.RXD
        andi  r1, 0x3F
        own   r2, r1
        ld    r3, [r2]
        st    r3, LU.TXD

        teste LU.EV1       ; drop any stale CS-rise from a prior truncated command
        ld    r2, LU.STAT
        tsti  r2, 0x20     ; live ev[1] (CS high) means this was a 1-byte command
        bnz   end_tx
        ld    r0, LU.RXD   ; command byte is still in LU.RXD
        ldi   r4, 0
        tsti  r0, 0x40     ; MS bit: auto-increment address
        bz    no_inc
        ldi   r4, 1
no_inc: tsti  r0, 0x80     ; R/W bit: 1 = read, 0 = write
        bnz   rd_prep

wr_loop:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    end_tx
        mov   r5, r7
        ld    r3, LU.RXD
        cmpi  r1, WHO_AM_I_ADDR
        bz    wr_skip
        own   r2, r1
        st    r3, [r2]
wr_skip:
        add   r1, r4
        andi  r1, 0x3F
        tsti  r5, EV_CS_RISE
        bnz   end_tx
        jmp   wr_loop

rd_prep:
        add   r1, r4
        andi  r1, 0x3F
        own   r2, r1
        ld    r3, [r2]
        st    r3, LU.TXD   ; pre-load next byte into tbuf
rd_loop:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    end_tx
        mov   r5, r7
        ld    r3, LU.RXD   ; drain dummy MOSI byte
        tsti  r5, EV_CS_RISE
        bnz   end_tx
        add   r1, r4
        andi  r1, 0x3F
        own   r2, r1
        ld    r3, [r2]
        st    r3, LU.TXD   ; pre-load next byte into tbuf
        jmp   rd_loop

end_tx: ldi   r2, 64
        own   r2, r2
        ld    r3, [r2]
        addi  r3, 1
        st    r3, [r2]
        notify 1
        jmp   idle
