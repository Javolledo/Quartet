; Sends a J1850 VPW frame: a start of frame, then symbols whose level alternates and whose length is the bit. It waits
; for a quiet bus, reads back every symbol, stops driving at once when another node wins the arbitration and then tries
; again. The bus is high while a node drives it: this one drives or releases, and a resistor pulls the bus down.
.pin   BUS, uio0
.equ DONE, 0            ; thread: frames that have left
.equ LOSSES, 1          ; thread: times that another node won
.equ COUNT, 2           ; host: bits of the frame
.equ SOF, 3             ; clocks of the start of frame
.equ IFS, 4             ; clocks of quiet bus before a frame
.equ MARGIN, 5          ; how early the edge of another node can be, and how late the bus can fall
.equ PASSIVE, 6         ; a passive 0 and 1, without MARGIN
.equ ACTIVE, 8          ; an active 0 and 1
.equ DATA, 16           ; the bits, the first one in the highest place of its word

; r0 time, r1 bits, r2 bits left in r1, r3 address, r4 bits left in the frame
send:   waite MAIL0             ;! old MAIL0: host order given before start must run (coded_family.py:31)
again:  ld r0, [IFS]
        sync r0
        waitp BUS, 1, to        ; z: it stayed quiet
        bz start
        waitp BUS, 0
        jmp again
start:  ld r0, [SOF]
        sync r0
        hi BUS
        ldi r3, DATA
        own r3, r3
        ld r4, [COUNT]
        ld r1, [r3]
        ldi r2, 16
        waitt r0
        z BUS
        call fall
passive:
        ld r0, [PASSIVE]
        or r1, r1
        bnn p0
        ld r0, [PASSIVE+1]
p0:     sync r0
        waitp BUS, 1, to
        bnz lost                ; somebody drives long before this symbol ends: a shorter one wins
        ld r0, [MARGIN]
        sync r0
        waitp BUS, 1, to        ; a node that is a little ahead: join it
        hi BUS
        call shift
        ld r0, [ACTIVE]
        or r1, r1
        bnn a0
        ld r0, [ACTIVE+1]
a0:     sync r0
        waitt r0
        z BUS
        call fall               ; still high: a longer active symbol wins
        call shift
        bnz passive
        ld r0, [DONE]
        addi r0, 1
        st r0, [DONE]
        jmp send
lost:   z BUS
        ld r0, [LOSSES]
        addi r0, 1
        st r0, [LOSSES]
        jmp again

fall:   ld r0, [MARGIN]
        sync r0
        waitp BUS, 0, to
        bz lost
        ret

; the next bit into the highest place of r1. z: the frame is over
shift:  add r1, r1
        djnz r2, more
        addi r3, 1
        ld r1, [r3]
        ldi r2, 16
more:   addi r4, -1
        ret
