; I2C target on one thread, without a line unit: a sensor with 256 registers. The first byte of a write is the register
; number, which goes up by one with every byte, written or read.
;
; A START or a STOP is a change of SDA while SCL stays high. Between transfers the thread waits on SDA, inside a byte
; it reads the two wires in turn. It never stretches.
;
; Spikes of 50 ns (UM10204), three clocks at 60 MHz: every edge and every bit gets a second look at the pin at least
; four clocks after the first, and two looks that differ on a bit get a third.
;
; The registers are words, the even one in the high byte. A word is read once, when its high byte is due, and written
; once, when its low byte is in: two bytes of one value never come from two different writes.
.pin SDA, uio0
.pin SCL, uio1
.equ ADDRESS, 0             ; host: own address, 7 bits
.equ SNAP, 1                ; thread: the word that is being sent
.equ HELD, 2                ; thread: 0x100 | high byte of a write, until its low byte comes
.equ COUNT, 3               ; thread: bytes that the controller has written into registers
.equ REGISTERS, 128         ; 128 words

; r0 register number, r2 word address, r4 bit count, r5 return address
        ldi r0, 0                   ; a read before any write starts at register 0
idle:   hi SDA
        waitp SDA, 1
        waitp SDA, 0
        waitp SDA, 0
        tstp SCL, 1
        bz idle

started:
        waitp SCL, 0
        waitp SCL, 0
        ldi osr, 0xFF               ; nothing but released bits
        ldih osr, 0xFF
        ldi isr, 0
        ldi r4, 7
        call bits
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
        waitp SCL, 1
        waitp SCL, 1
        waitp SCL, 0
        waitp SCL, 0
        hi SDA                      ; the acknowledge ends here, not after the set-up of the next byte
        call byte
        mov r0, isr                 ; the register number
        lo SDA
        waitp SCL, 1
        waitp SCL, 1
        waitp SCL, 0
        waitp SCL, 0
        hi SDA
store:  call byte
        lo SDA
        tsti r0, 1                  ; the rest goes during the ninth clock, which is waited for after it
        bnz odd
        mov r1, isr
        ldih r1, 1
        st r1, [HELD]
        jmp stored
odd:    call word
        ld r1, [HELD]
        cmpi r1, 0
        bz only_low
        swap r1, r1
        addi r1, -1                 ; the high byte that was held, in its place
        jmp merge
only_low:
        ld r1, [r2]
        swap r1, r1
        andi r1, 0xFF
        swap r1, r1
merge:  or r1, isr
        st r1, [r2]
        ldi r1, 0
        st r1, [HELD]
stored: addi r0, 1
        andi r0, 0xFF
        ld r1, [COUNT]
        addi r1, 1
        st r1, [COUNT]
        waitp SCL, 1
        waitp SCL, 1
        waitp SCL, 0
        waitp SCL, 0
        hi SDA
        jmp store

; The address was acknowledged and SCL is low.
sending:
        call word                   ; also for an odd first register
        ld r1, [r2]
        st r1, [SNAP]
        call fetch
        waitp SCL, 1
        waitp SCL, 1
        waitp SCL, 0                ; the acknowledge clock
        waitp SCL, 0
send:   out SDA, msb                ; first bit, at once after the fall
        ldi isr, 0
        ldi r4, 8
        call rest                   ; the last bit that goes out is the released one, for the answer of the controller
        addi r0, 1
        andi r0, 0xFF
        tsti r0, 1
        bnz same_word
        call word
        ld r1, [r2]
        st r1, [SNAP]
same_word:
        call fetch
        waitp SCL, 1
        waitp SCL, 1
        in SDA, msb
        tsti isr, 1
        bz looks_acked
        tstp SDA, 1
        bnz idle                    ; refused: a STOP or a repeated START follows
        tstp SDA, 1
        bnz idle
        jmp acked
looks_acked:
        tstp SDA, 0
        bnz acked
        tstp SDA, 0
        bz idle
acked:  waitp SCL, 0
        waitp SCL, 0
        jmp send

; osr = the byte of register r0 from SNAP, followed by a 1
fetch:  ld r1, [SNAP]
        tsti r0, 1
        bnz low_byte
        swap r1, r1
low_byte:
        andi r1, 0xFF
        swap r1, r1
        addi r1, 127
        addi r1, 1
        mov osr, r1
        ret

; r2 = address of the word of register r0
word:   shr r2, r0
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
        ret

; Receives a byte into isr.
byte:   ldi osr, 0xFF
        ldih osr, 0xFF
        ldi isr, 0
        ldi r4, 8
; r4 bits: drives SDA from osr after each fall of SCL, the last one too, and reads it into isr.
bits:   out SDA, msb
rest:   waitp SCL, 1
        waitp SCL, 1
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
        tstp SDA, 1
        bnz from_high
        tstp SDA, 1
        bnz from_high
        tstp SCL, 1                 ; the two were read apart: SDA counts only if SCL is still high
        bz fell_high
        ldi r4, 0
        jmp condition
fell_high:
        tstp SCL, 0                 ; high again: a spike
        bz from_high
        out SDA, msb
        djnz r4, rest
        ret
from_low:                           ; a rise of SDA would be a STOP
        tstp SCL, 1
        bz fell_low
        tstp SDA, 0
        bnz from_low
        tstp SDA, 0
        bnz from_low
        tstp SCL, 1
        bz fell_low
        ldi r4, 1
        jmp condition
fell_low:
        tstp SCL, 0
        bz from_low
        out SDA, msb
        djnz r4, rest
        ret

; r4: 0 after a START, 1 after a STOP. A high byte that waits for its low byte is written now.
condition:
        ld r1, [HELD]
        cmpi r1, 0
        bz held_done
        call word
        swap r1, r1
        addi r1, -1
        ld r5, [r2]
        andi r5, 0xFF
        or r1, r5
        st r1, [r2]
        ldi r1, 0
        st r1, [HELD]
held_done:
        cmpi r4, 0
        bnz idle
        jmp started
