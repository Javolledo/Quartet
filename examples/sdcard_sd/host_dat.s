; SD host, DAT lines: receives or sends one data block, 1 or 4 bits wide. It is the partner of host_cmd.s.
; In the page of the partner:
;   0 job: 1 receive, 2 send, 3 receive slow, 4 send slow, and 4 more with four lines. The thread writes 0 at the end
;   1 words, CRC included   2 address of the first   3 DIV   4 DIV / 2 - 9
;   5 the last four samples. Receive: the end bit. Send: CRC status and its end bit, 5 = accepted
;   6 clocks of the chip to wait for the CRC status   7 1 = no CRC status came
; Receive waits for the start bit for ever. The host stops it with RUN.
;
; Fast is DIV = 8: two instructions for each clock of SD, in an order that never changes. CLK falls one clock after the
; slot F and is high in the next one, R... until the next F, where `in` still samples the level before the falling edge.
; Slow is DIV = 32 or more, a multiple of 4, with deadlines.

.pin  DAT, uio0            ; DAT0 to DAT3 are uio0 to uio3
.pin  CLK, uio5
.equ  FREE, 0x0F00         ; releases the four

start:  li    r4, FREE
        st    r4, SYS.PORTZ
        ldi   r0, 0
        st    r0, PAIR.0
main:   waite MAIL0        ;! old MAIL0: start clears PAIR.0, so early wake jumps back to start
        ldi   osr, 0       ; the start bits
        st    osr, PAIR.7
        li    r4, FREE
        ld    r0, PAIR.0
        ld    r2, PAIR.1
        ld    r1, PAIR.2
        teste LU.EV1
        cmpi  r0, 1
        bz    get1
        cmpi  r0, 2
        bz    put1
        cmpi  r0, 5
        bz    get4
        cmpi  r0, 6
        bz    put4
        ld    r4, PAIR.3   ;@ r4 = 32..390
        cmpi  r0, 4
        bz    sput1
        cmpi  r0, 8
        bz    sput4
        ld    r5, PAIR.3   ;@ r5 = 32..390
        addi  r5, -12      ; from the sync to the slot before the first `in`
        addi  r1, -1
        cmpi  r0, 3
        bz    sget1
        cmpi  r0, 7
        bz    sget4
        jmp   start

; ---- receive, fast
get4:   addi  r1, -1
        waite LU.EV1       ; R. The start bit has just been sampled
        in    DAT, msb, x4 ; F. First four bits
        nop
g4:     in    DAT, msb, x4
        addi  r1, 1
        in    DAT, msb, x4
        nop
        in    DAT, msb, x4
        st    isr, [r1]
        in    DAT, msb, x4 ; of the next word, or the end bits
        djnz  r2, g4
        jmp   got

get1:   addi  r1, -1
        waite LU.EV1
        in    DAT, msb     ; bit 1
        nop
g1:     in    DAT, msb     ; bit 2
        ldi   r0, 12
g1b:    in    DAT, msb     ; bits 3 to 14
        djnz  r0, g1b
        in    DAT, msb
        addi  r1, 1
        in    DAT, msb
        st    isr, [r1]
        in    DAT, msb
        djnz  r2, g1
got:    st    isr, PAIR.5
done:   ldi   r0, 0
        st    r0, PAIR.0
        notify 1
        jmp   main

; ---- send, fast. After the CRC the buffer has a word of ones: the end bit. It lasts one clock of SD: no jump fits after it
put4:   waitp CLK, 1       ; F
        nop
        out   DAT, msb, x4 ; F. Start bits
        ld    osr, [r1]
        out   DAT, msb, x4
        nop
p4:     out   DAT, msb, x4
        addi  r1, 1
        out   DAT, msb, x4
        nop
        out   DAT, msb, x4
        ld    osr, [r1]
        out   DAT, msb, x4 ; of the next word, or the end bits
        djnz  r2, p4
        st    r4, SYS.PORTZ
        jmp   status

put1:   waitp CLK, 1
        nop
        out   DAT, msb
        ld    osr, [r1]
        out   DAT, msb
        nop
p1:     out   DAT, msb
        ldi   r0, 12
p1b:    out   DAT, msb
        djnz  r0, p1b
        out   DAT, msb
        addi  r1, 1
        out   DAT, msb
        ld    osr, [r1]
        out   DAT, msb
        djnz  r2, p1
        st    r4, SYS.PORTZ ; F
        nop
status: teste LU.EV1       ; F. Zeros of our own data
        ld    r0, PAIR.6
        sync  r0           ; F. The start bit of the status comes two clocks of SD after our end bit, or later
        waite LU.EV1, to   ; R
        in    DAT, msb
        bz    none
        in    DAT, msb
        nop
        in    DAT, msb
        nop
        in    DAT, msb
        jmp   got
none:   ldi   r0, 1
        st    r0, PAIR.7
        jmp   done

; ---- receive, slow
sget4:  waite LU.EV1
        sync  r5
sg4:    ldi   r3, 4
sg4b:   waitt r4
        in    DAT, msb, x4
        djnz  r3, sg4b
        addi  r1, 1
        st    isr, [r1]
        djnz  r2, sg4
        waitt r4
        in    DAT, msb, x4
        jmp   got

sget1:  waite LU.EV1
        sync  r5
sg1:    ldi   r3, 16
sg1b:   waitt r4
        in    DAT, msb
        djnz  r3, sg1b
        addi  r1, 1
        st    isr, [r1]
        djnz  r2, sg1
        waitt r4
        in    DAT, msb
        jmp   got

; ---- send, slow
sput4:  call  low
        out   DAT, msb, x4
sp4:    ld    osr, [r1]
        addi  r1, 1
        ldi   r3, 4
sp4b:   waitt r4
        out   DAT, msb, x4
        djnz  r3, sp4b
        djnz  r2, sp4
        ld    osr, [r1]
        waitt r4
        out   DAT, msb, x4
        jmp   sstat

sput1:  call  low
        out   DAT, msb
sp1:    ld    osr, [r1]
        addi  r1, 1
        ldi   r3, 16
sp1b:   waitt r4
        out   DAT, msb
        djnz  r3, sp1b
        djnz  r2, sp1
        ld    osr, [r1]
        waitt r4
        out   DAT, msb
sstat:  li    r0, FREE
        waitt r4
        st    r0, SYS.PORTZ
        mov   r5, r4
        addi  r5, -16
        teste LU.EV1
        ld    r0, PAIR.6
        sync  r0
        waite LU.EV1, to
        bz    none
        sync  r5
        ldi   r3, 4
ss:     waitt r4
        in    DAT, msb
        djnz  r3, ss
        jmp   got

; Waits until just after a falling edge of CLK.
low:    waitp CLK, 0
        waitp CLK, 1
        ld    r0, PAIR.4   ;@ r0 = 7..186
        sync  r0
        waitt r4
        ret
