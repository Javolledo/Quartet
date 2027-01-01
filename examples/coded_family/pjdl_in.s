; Receives PJDL frames. Three synchronization pads start a frame, the first one behind a preamble if there is one, and
; each byte has its own pad: a long high, a low bit, and eight bits, least significant first, sampled at their middle
; from the fall of the pad. A short high behind a byte is the sender that keeps the bus busy for a response: the frame
; is over. Bytes go to a ring, one in each word, and END after the last one of a frame.
.pin   LINE, uio1
.equ HEAD, 0            ; thread: words put in the ring
.equ TAIL, 1            ; host: words taken from it
.equ LOST, 2            ; thread: words dropped because the ring was full
.equ PADMIN, 3          ; clocks of high that are a pad
.equ HALF, 4            ; half a data bit
.equ BIT, 5
.equ QUIET, 6           ; low for so long: the frame has ended
.equ PADMAX, 7          ; a longer high is no pad
.equ GAP, 8             ; low that no frame has inside: a byte of zeros is nine bits low
.equ BUSY, 9            ; the longest high that keeps the bus busy, with what the last bit may be late
.equ RING, 128          ; 128 words
.equ END, 0x100         ; high byte 1: after the last byte of a frame

; r0 start of the high, r1 bits left, r2 pads of the frame start still to come, r3 r4 r6 scratch, r7 bits
frame:  ldi r2, 3
        waitp LINE, 0
        waitp LINE, 1
        now r0
        jmp high
next:   now r0                  ; the end of the last bit: a pad may go on from it
        tstp LINE, 1
        bnz high
        ld r6, [QUIET]
        sync r6
        waitp LINE, 1, to
        bz over
        now r0
high:   ld r6, [PADMAX]
        sync r6
        waitp LINE, 0, to
        bz long
        now r3
        sub r3, r0
        ld r6, [PADMIN]
        cmp r3, r6
        bn short
fell:   ld r6, [HALF]
        sync r6
        ld r6, [BIT]
        waitt r6
        tstp LINE, 0            ; the low bit of the pad
        bz broken
        or r2, r2
        bz data
        addi r2, -1
        jmp ends
data:   ldi r1, 8
bit:    waitt r6
        in LINE
        djnz r1, bit
        swap r7, r7
        andi r7, 0xFF
        ld r6, [HALF]
        sync r6                 ; before put, which would make it late
        call put
        jmp end
ends:   ld r6, [HALF]
        sync r6
end:    waitt r6
        jmp next

long:   cmpi r2, 3
        bnz broken
        waitp LINE, 0           ; a preamble, which goes on into the first pad
        jmp fell
short:  or r2, r2
        bnz frame               ; noise before a frame means nothing
        ld r6, [BUSY]
        cmp r3, r6
        bnn broken
over:   cmpi r2, 0
        bnz frame               ; not even the start was whole
        ldi r7, 0
        ldih r7, 1              ; END
        call put
        jmp frame
broken: cmpi r2, 3
        bz frame
        ldi r7, 0
        ldih r7, 2              ; 0x200: the frame is spoilt. Nothing counts until the line is quiet
        call put
flush:  waitp LINE, 0
        ld r6, [GAP]
        sync r6
        waitp LINE, 1, to
        bnz flush
        jmp frame

put:    ld r3, [HEAD]
        ld r4, [TAIL]
        mov r6, r3
        sub r6, r4
        cmpi r6, 128
        bnn full
        mov r4, r3
        andi r4, 127
        addi r4, 64             ; RING does not fit in one addi
        addi r4, RING-64
        own r4, r4
        st r7, [r4]
        addi r3, 1
        st r3, [HEAD]
        notify 1
        ret
full:   ld r3, [LOST]
        addi r3, 1
        st r3, [LOST]
        ret
