; HDMI CEC, the initiator: waits for a free line, sends a message, and stops if nobody takes a byte, or at once if the
; line is low while it lets go. That is another initiator, which then has the line, or a follower that reports an error.
; Times are units of 0.15 ms, all from the falling edge of the bit.
.pin   LINE, uio0
.equ UNIT, 0            ; clocks of a unit
.equ COUNT, 1           ; host: bytes
.equ FREE, 2            ; host: units that the line has to be high before the start
.equ EXPECT, 3          ; host: level of a good acknowledge bit: 0, or 1 in a broadcast
.equ STATUS, 4          ; thread: bytes that were acknowledged, and TAKEN
.equ DONE, 5            ; thread: messages finished
.equ LAST, 6            ; clocks of a unit without the last MARGIN
.equ BYTES, 8           ; host: in the high half the byte, and below it a 1 in the last one (EOM)
.equ TAKEN, 0x40         ; somebody else had the line low
.equ MARGIN, 64         ; clocks before an edge of our own in which nobody looks
.equ START_LOW, 24      ; 3.6 ms: up to 3.9 with a slow rise
.equ START_REST, 4      ; to 4.2 ms: from then on the line is high, whoever started with us
.equ START_WATCH, 2     ; to 4.5 ms
.equ ZERO_LOW, 10       ; 1.5 ms
.equ ONE_LOW, 4         ; 0.6 ms
.equ ZERO_REST, 4       ; to 2.1 ms, after the latest end of a 0, 1.7 ms, and a slow rise
.equ TO_SAMPLE, 3       ; of a 1: 1.05 ms
.equ ONE_WATCH, 9       ; from there to 2.4 ms
.equ ACK_REST, 6        ; of an acknowledge bit, from a unit after its sample to 2.1 ms
.equ WATCH, 2           ; from 2.1 ms to 2.4 ms

; r0 UNIT, r1 address of the next byte, r2 bits left, r3 bytes left, r4 bytes acknowledged, r6 the byte
wait:   waite MAIL0             ;! old MAIL0: host order given before start must run (pulse_family.py:47)
        ld r0, [UNIT]
        ldi r1, BYTES
        own r1, r1
        ld r3, [COUNT]
        ldi r4, 0
busy:   ld r2, [FREE]
        sync r0
        waitp LINE, 1, to
        bz busy
quiet:  waitp LINE, 0, to
        bnz busy
        waitt r0
        djnz r2, quiet

        ldi r2, 100
        sync r2
        lo LINE, t
        ldi r2, START_LOW
        call units
        z LINE, t
        ldi r2, START_REST
        call units
        ldi r2, START_WATCH
        call watch
byte:   ld r6, [r1]
        addi r1, 1
        ldi r7, 9
bit:    lo LINE, t
        or r6, r6
        bn one
        ldi r2, ZERO_LOW
        call units
        z LINE, t
        ldi r2, ZERO_REST
        call units
        ldi r2, WATCH
        jmp rest
one:    ldi r2, ONE_LOW
        call units
        z LINE, t
        ldi r2, TO_SAMPLE
        call units
        ldi r2, ONE_WATCH
rest:   call watch
        add r6, r6
        djnz r7, bit

        lo LINE, t              ; the acknowledge bit
        ldi r2, ONE_LOW
        call units
        z LINE, t
        ldi r2, TO_SAMPLE
        call units
        waitt r0
        ldi r6, 1
        tstp LINE, 1
        bnz seen
        ldi r6, 0
seen:   ld r7, [EXPECT]
        cmp r6, r7
        bnz end                 ; not acknowledged
        addi r4, 1
        ldi r2, ACK_REST
        call units
        ldi r2, WATCH
        call watch
        djnz r3, byte
        jmp end
beaten: addi r4, TAKEN
end:    st r4, [STATUS]
        ld r2, [DONE]
        addi r2, 1
        st r2, [DONE]
        notify 1
        jmp wait

units:  waitt r0
        djnz r2, units
        ret

; as units, and from the deadline on the line has to stay high
watch:  ld r0, [LAST]
        waitt r0
        ld r0, [UNIT]
look:   waitp LINE, 0, to
        bnz beaten
        djnz r2, more
        ldi r2, MARGIN
        waitt r2
        ret
more:   waitt r0
        jmp look
