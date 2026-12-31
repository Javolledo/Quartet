; Fast SPI target implementing the 64-register LIS3DH sensor protocol (modes 0 and 3).
; Two threads share one line unit: this thread handles even addresses (A0 = 0) and
; all subsequent bytes; the partner thread handles odd addresses (A0 = 1) in parallel.
; Data page:
;   [0..127]  4 mirrors of the 32 even registers (reg[2k] at k, k+32, k+64, k+96)
;   [128]     transaction count
;   [129]     initial TXC
;   [130]     base address of partner thread's data page (32 odd registers, 4 mirrors)

.pin MOSI, ui4
.equ WHO_AM_I_ADDR, 0x0F
.equ EV_RXF, 2
.equ EV_CS_RISE, 8
.equ COUNT_OFF, 128
.equ TXC_OFF, 129
.equ ODD_BASE_OFF, 130
.equ TXC_XOR, 0            ; nonzero only for negative control

        ldi   r0, TXC_OFF
        own   r0, r0
        ld    r0, [r0]
        li    r1, TXC_XOR
        xor   r0, r1
        st    r0, LU.TXC

idle:   waite LU.RXF       ; wakes on bit 6 of command: LU.RXD = {RW, MS, A5..A1}
        ld    r0, LU.RXD
        own   r2, r0
        ld    r3, [r2]     ; reg[2k] ready before A0 is sampled
        tstp  MOSI, 1      ; A0 is already stable on MOSI half an SCK before bit 7
        bnz   was_odd      ; partner thread writes LU.TXD when A0 = 1
        st    r3, LU.TXD   ; queued in 26-29 clocks from 7th rising edge (3 MHz)
        ldi   r1, 0
        jmp   after_tx
was_odd:
        ldi   r1, 1

after_tx:
        mov   r2, r0
        andi  r2, 0x1F
        shl   r2, r2
        or    r1, r2       ; full 6-bit register address (0..63)

        teste LU.EV1       ; drop any stale CS-rise from a prior truncated command
        ld    r2, LU.STAT
        tsti  r2, 0x20     ; live ev[1] (CS high) means 1-byte command
        bnz   end_tx

        ldi   r4, 0
        tsti  r0, 0x20     ; MS bit (bit 5 of 7-bit prefix)
        bz    no_inc
        ldi   r4, 1
no_inc: tsti  r0, 0x40     ; R/W bit (bit 6 of 7-bit prefix): 1 = read, 0 = write
        bnz   rd_prep

wr_loop:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    end_tx
        mov   r6, r7
        ld    r3, LU.RXD
        cmpi  r1, WHO_AM_I_ADDR
        bz    wr_skip
        call  write_reg
wr_skip:
        add   r1, r4
        andi  r1, 0x3F
        tsti  r6, EV_CS_RISE
        bnz   end_tx
        jmp   wr_loop

rd_prep:
        add   r1, r4
        andi  r1, 0x3F
        call  read_reg
        st    r3, LU.TXD   ; pre-load next byte into tbuf
rd_loop:
        waite LU.RXF | LU.EV1, get
        tsti  r7, EV_RXF
        bz    end_tx
        mov   r6, r7
        ld    r3, LU.RXD   ; drain dummy MOSI byte
        tsti  r6, EV_CS_RISE
        bnz   end_tx
        add   r1, r4
        andi  r1, 0x3F
        call  read_reg
        teste LU.EV1       ; if CS already rose during read_reg, do not pollute next transfer
        bnz   end_tx
        st    r3, LU.TXD   ; pre-load next byte into tbuf
        jmp   rd_loop

end_tx: ldi   r2, COUNT_OFF
        own   r2, r2
        ld    r3, [r2]
        addi  r3, 1
        st    r3, [r2]
        notify 1
        jmp   idle

; --- Subroutines (r5 = link register) ---
; read_reg: r1 = addr (0..63) -> r3 = reg[r1]
read_reg:
        shr   r2, r1
        tsti  r1, 1
        bnz   rr_odd
        own   r2, r2
        ld    r3, [r2]
        ret
rr_odd: ldi   r3, ODD_BASE_OFF
        own   r3, r3
        ld    r3, [r3]
        add   r2, r3
        ld    r3, [r2]
        ret

; write_reg: r1 = addr (0..63), r3 = byte -> updates all 4 mirrors
write_reg:
        shr   r2, r1
        tsti  r1, 1
        bnz   wr_odd
        own   r2, r2
        jmp   wr_do
wr_odd: ldi   r0, ODD_BASE_OFF
        own   r0, r0
        ld    r0, [r0]
        add   r2, r0
wr_do:  st    r3, [r2]
        st    r3, [r2+32]
        addi  r2, 64
        st    r3, [r2]
        st    r3, [r2+32]
        ret
