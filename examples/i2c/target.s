; I2C target on one thread, without a line unit: a sensor with 256 registers. The first byte of a write is the register
; number, which goes up by one with every byte, written or read.
;
; A START or a STOP is a change of SDA while SCL stays high. Between transfers the thread waits on SDA. Wherever a
; controller can move SDA in a high time of SCL it reads the two wires in turn; it waits on SCL alone only while SCL is
; low or the chip itself holds SDA down. A controller may end a read with a STOP in the acknowledge clock. It never
; stretches.
;
; Spikes of 50 ns (UM10204), three clocks at 60 MHz: every edge and every bit gets a second look at the pin at least
; four clocks after the first. An edge that the second look does not see is waited for again, and two looks that differ on a
; bit get a third.
;
; The registers are words, the even one in the high byte. A word is read once, when its high byte is due, and written
; once, when its low byte is in: two bytes of one value never come from two different writes.
.pin SDA, uio0
.pin SCL, uio1
.equ ADDRESS, 0             ; host: own address, 7 bits
.equ SNAP, 1                ; thread: the word that is being sent
.equ HELD, 2                ; thread: 1 while the high byte of a write waits in r3 for its low byte
.equ COUNT, 3               ; thread: bytes that the controller has written into registers
.equ REGISTERS, 128         ; 128 words

; r0 register number, r2 word address, r3 the word of a write, r4 bit count, r5 return address
        ldi r0, 0                   ; a read before any write starts at register 0
        st r0, [HELD]               ; RUN keeps the page, but the old write cannot continue
idle:   hi SDA
        waitp SDA, 1
stopped:                            ; SDA has just been high: the next START may be here already, SDA low
        waitp SDA, 0
        tstp SCL, 1
        bnz check
        tstp SCL, 1                 ; a short low during the START
        bz idle
check:  tstp SDA, 0
        bz stopped

started:
        ldi isr, 0
        not osr, isr                ; nothing but released bits
        ldi r4, 8
        call from_low               ; SCL falls, or it is a STOP; then seven bits
address:
        mov r1, isr
        ld r2, [ADDRESS]
        cmp r1, r2
        bnz idle
        ldi r4, 1
        call bits                   ; read or write
        lo SDA                      ; acknowledge
        tsti isr, 1
        bnz sending

        ldi r1, 0
        st r1, [HELD]
up1:    waitp SCL, 1
        tstp SCL, 1
        bz up1
dn1:    waitp SCL, 0
        tstp SCL, 0
        bz dn1
        hi SDA                      ; the acknowledge ends here, not after the set-up of the next byte
        call byte
        mov r0, isr                 ; the register number
        lo SDA
        call word                   ; for a write that begins at an odd register
up2:    waitp SCL, 1
        tstp SCL, 1
        bz up2
dn2:    waitp SCL, 0
        tstp SCL, 0
        bz dn2
        hi SDA
; The byte is stored under the acknowledge, which has to end with the ninth clock: held longer, it hides the STOP that
; may come next. So only what cannot wait is done here, 13 instructions at most; the count follows.
store:  call byte
        lo SDA
        tsti r0, 1
        bnz odd
        call word
        mov r3, isr
        swap r3, r3                 ; in its place, until the low byte comes
        ldi r1, 1
        st r1, [HELD]
        jmp stored
odd:    ld r1, [HELD]
        cmpi r1, 0
        bnz merge
        ld r3, [r2]                 ; the write began here: the high byte stays
        swap r3, r3
        andi r3, 0xFF
        swap r3, r3
merge:  or r3, isr
        st r3, [r2]
        ldi r1, 0
        st r1, [HELD]
stored: waitp SCL, 1
        tstp SCL, 1
        bz stored
dn3:    waitp SCL, 0
        tstp SCL, 0
        bz dn3
        hi SDA                      ; the acknowledge ends here
        addi r0, 1
        andi r0, 0xFF
        ld r1, [COUNT]
        addi r1, 1
        st r1, [COUNT]
        jmp store

; The address was acknowledged and SCL is low. An odd register leaves little time: the clock of the acknowledge is met first,
; and osr gets its bits while SCL is high.
sending:
        call word                   ; also for an odd first register
        ld r1, [r2]
        st r1, [SNAP]
up4:    waitp SCL, 1
        tstp SCL, 1
        bz up4
        ldi r3, 0xFF                ; goes under a byte: the ninth bit that goes out is released
        tsti r0, 1
        bz first
        swap r1, r1
first:  or r1, r3
        mov osr, r1
        ldi r4, 8
dn4:    waitp SCL, 0
        tstp SCL, 0
        bz dn4
        out SDA, msb                ; the first bit goes out where our acknowledge ends
transmit:
        call rest
; The next byte is fetched before the controller answers, into r1: osr gets it only if the byte was acknowledged. The
; clock of the answer is watched like a bit, and it has to be reached early, so nothing is called on the way.
send:   addi r0, 1
        andi r0, 0xFF
        tsti r0, 1
        bz high_byte
low_byte:
        ld r1, [SNAP]
        swap r1, r1
        jmp picked
high_byte:
        shr r2, r0
        addi r2, REGISTERS - 256    ; own takes the low byte. Subtracting 128 saves an instruction
        own r2, r2
        ld r1, [r2]
        st r1, [SNAP]
picked: or r1, r3
        ldi r4, 1
        call answer
        tsti isr, 1
        bnz idle                    ; refused: nothing went out at the fall, what is left in osr is ones
        ldi r4, 8
        jmp transmit

; r2 = address of the word of register r0
word:   shr r2, r0
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
        ret

; The clock of the controller's answer: rest, but the byte in r1 goes to osr only if the answer is an acknowledge.
answer: waitp SCL, 1
        tstp SCL, 1
        bz answer
        in SDA, msb
        in SDA, msb                 ; sample twice before the controller can release SDA at the fall
        andi isr, 3
        bz answered
        cmpi isr, 3
        bz from_high                ; refused
        in SDA, msb                 ; the two differed
        tsti isr, 1
        bnz from_high
answered:
        mov osr, r1
        jmp from_low

; Receives a byte into isr.
byte:   ldi osr, 0xFF
        ldih osr, 0xFF
        ldi isr, 0
        ldi r4, 8
; r4 bits: drives SDA from osr after each fall of SCL, the last one too, and reads it into isr.
bits:   out SDA, msb
rest:   waitp SCL, 1
        tstp SCL, 1
        bz rest
        in SDA, msb
        tsti isr, 1
        bz looks_low
        tstp SDA, 1
        bnz from_high
        tstp SDA, 1
        bnz from_high
        addi isr, -1                ; it was a 0
        jmp from_low
looks_low:
        tstp SDA, 0
        bnz from_low
        tstp SDA, 0
        bnz from_low
        addi isr, 1                 ; it was a 1
from_high:                          ; a fall of SDA would be a START
        tstp SCL, 1
        bz fell_high
look_high:
        tstp SDA, 1
        bnz from_high
        in SDA, msb                 ; confirm the change, then look at SCL in the very next turn
        tstp SCL, 1
        bnz restart
        tstp SCL, 0                 ; still low: the bit ended
        bnz ended
restart:
        tsti isr, 1
        bnz same_high
        jal r4, flush
        ldi isr, 0
        not osr, isr
        ldi r4, 7                   ; SDA is released already. Go straight to the first address bit.
first0: waitp SCL, 0
        tstp SCL, 0
        bz first0
        call rest
        jmp address
same_high:
        shr isr, isr
        jmp look_high
fell_high:
        tstp SCL, 0
        bz look_high
        out SDA, msb
        djnz r4, rest
        ret
from_low:                           ; a rise of SDA would be a STOP
        tstp SCL, 1
        bz fell_low
look_low:
        tstp SDA, 0
        bnz from_low
        in SDA, msb                 ; confirm the change, then look at SCL in the very next turn
        tstp SCL, 1
        bnz stop
        tstp SCL, 0                 ; still low: the bit ended
        bnz ended
stop:
        tsti isr, 1
        bz same_low
        jal r4, flush
        jmp stopped
same_low:
        shr isr, isr
        jmp look_low
fell_low:
        tstp SCL, 0
        bz look_low
        out SDA, msb
        djnz r4, rest
        ret

ended:  shr isr, isr               ; drop the extra sample of SDA
        out SDA, msb
        djnz r4, rest
        ret

; A START or STOP ends the write. Return straight to the right path: after a START we have only 600 ns of
; hold and 1300 ns of SCL low to store the high byte and see SCL low twice.
flush:
        ld r1, [HELD]
        cmpi r1, 0
        bz held_done
        ld r5, [r2]
        andi r5, 0xFF
        or r5, r3
        st r5, [r2]
        ldi r1, 0
        st r1, [HELD]
held_done:
        jr r4
