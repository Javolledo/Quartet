; HDMI CEC, the initiator: waits for a free line, sends a message, and stops if another one wins the line or if nobody
; takes a byte. Times are units of 0.15 ms, all from the falling edge of the bit.
.pin   LINE, uio0
.equ UNIT, 0            ; clocks of a unit
.equ COUNT, 1           ; host: bytes
.equ FREE, 2            ; host: units that the line has to be high before the start
.equ EXPECT, 3          ; host: level of a good acknowledge bit: 0, or 1 in a broadcast
.equ STATUS, 4          ; thread: bytes that were acknowledged, and ARBITRATION
.equ DONE, 5            ; thread: messages finished
.equ BYTES, 8           ; host: in the high half the byte, and below it a 1 in the last one (EOM)
.equ ARBITRATION, 0x40
.equ START_LOW, 24      ; 3.6 ms: up to 3.9 with a slow rise
.equ START_HIGH, 6      ; 0.9 ms
.equ ZERO_LOW, 10       ; 1.5 ms
.equ ONE_LOW, 4         ; 0.6 ms
.equ TO_SAMPLE, 3       ; of a 1: 1.05 ms
.equ REST, 9            ; of a 1, to 2.4 ms

; r0 UNIT, r1 address of the next byte, r2 bits left, r3 bytes left, r4 bytes acknowledged, r6 the byte
wait:   waite MAIL0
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
        ldi r2, START_HIGH
        call units
byte:   ld r6, [r1]
        addi r1, 1
        ldi r7, 9
bit:    lo LINE, t
        or r6, r6
        bn one
        ldi r2, ZERO_LOW
        call units
        z LINE, t
        ldi r2, ONE_LOW+TO_SAMPLE+REST-ZERO_LOW
        call units
        jmp next
one:    ldi r2, ONE_LOW
        call units
        z LINE, t
        ldi r2, TO_SAMPLE
        call units
        waitt r0                ; the time of the sample
        tstp LINE, 1
        bz beaten               ; somebody else sends a 0
        ldi r2, REST-1
        call units
next:   add r6, r6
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
        ldi r2, REST-1
        call units
        djnz r3, byte
        jmp end
beaten: addi r4, ARBITRATION
end:    st r4, [STATUS]
        ld r2, [DONE]
        addi r2, 1
        st r2, [DONE]
        notify 1
        jmp wait

units:  waitt r0
        djnz r2, units
        ret
