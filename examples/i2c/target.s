; I2C target on one thread, without a line unit: a sensor with 256 registers. The first byte of a write is the register
; number, which goes up by one with every byte, written or read.
;
; A START or a STOP is a change of SDA while SCL stays high. Between transfers the thread waits on both wires. Wherever
; a controller can move SDA in a high time of SCL it reads the two wires in turn; it waits on SCL alone only while SCL
; is low or the chip itself holds SDA down. A controller may end a read with a STOP in the acknowledge clock. It never
; stretches.
;
; Spikes of 50 ns (UM10204), three clocks at 60 MHz: every waited edge gets a back-to-back confirmation at least four
; clocks later, every bit takes three samples, and START/STOP take two looks at SDA and three at SCL (two of three)
; within the 600 ns START hold.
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
id_hi:  waitp SDA, 1                ; wait until both wires are high before watching for START
        in SCL, msb
        in SDA, msb
        in SCL, msb
        andi isr, 7
        cmpi isr, 7
        bnz id_hi
        jmp stopped

; A STOP ends the write: flush a waiting high byte before returning to stopped.
flush_stop:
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
stopped:                            ; SDA and SCL are both high: a fall of SDA while SCL stays high is a START
        tstp SDA, 1
        bz st_sda
        tstp SCL, 1
        bnz stopped
        tstp SCL, 0
        bnz idle                    ; SCL really fell
        in SDA, msb                 ; low spike on SCL: SDA may have fallen right before it
        in SCL, msb
        in SDA, msb
        in SCL, msb
        andi isr, 0x0F
        cmpi isr, 5
        bnz stopped
        jmp st_ready
st_sda: in SCL, msb                 ; SCL#1, SCL#2, SDA#2, SCL#3
        in SCL, msb
        in SDA, msb
        in SCL, msb
        tsti isr, 2
        bnz stopped                 ; low spike on SDA
        andi isr, 0x0D
        cmpi isr, 5
        bn idle                     ; SCL fell (or high spike on SCL while SCL is low)
        cmpi isr, 8
        bz idle
st_ready:
        ldi r1, 0                   ; HELD is already 0 when entering from stopped
        jmp st_wait

; A START ends any pending write before the first address clock rises (600 ns hold + 1300 ns low).
started:
        ld r1, [HELD]
        cmpi r1, 0
        bz st_wait
        ld r5, [r2]
        andi r5, 0xFF
        or r5, r3
        st r5, [r2]
        ldi r1, 0
        st r1, [HELD]
st_wait:
        not osr, r1                 ; r1 is 0: nothing but released bits
        ldi r4, 8                   ; SCL falls, or it is a STOP; then seven bits
        call fl_loop                ; r1 is 0, so fell sets isr = 0
st_addr:
        mov r1, isr
        ld r2, [ADDRESS]
        cmp r1, r2
        bnz idle
        ldi r4, 1
        call bits                   ; read or write
        lo SDA                      ; acknowledge
        tsti isr, 1
        bnz sending

        call ack_wait
        hi SDA                      ; the acknowledge ends here, not after the set-up of the next byte
        call byte
        mov r0, isr                 ; the register number
        lo SDA
        call word                   ; for a write that begins at an odd register
        call ack_wait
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
stored: call ack_wait
        hi SDA                      ; the acknowledge ends here
        addi r0, 1
        andi r0, 0xFF
        ld r1, [COUNT]
        addi r1, 1
        st r1, [COUNT]
        jmp store

; Waits for SCL high and low twice each on the ninth clock (acknowledge).
ack_wait:
        waitp SCL, 1
        tstp SCL, 1
        bz ack_wait
ack_lo: waitp SCL, 0
        tstp SCL, 0
        bz ack_lo
        ret

; The address was acknowledged and SCL is low. Wait for the acknowledge clock to rise early so even an odd
; register at 492 kbit/s never misses it, then finish preparing osr during SCL high before waiting for the fall.
sending:
        call word                   ; also for an odd first register
        ld r1, [r2]
        st r1, [SNAP]
s_hi:   waitp SCL, 1
        tstp SCL, 1
        bz s_hi
        ldi r3, 0xFF                ; goes under a byte: the ninth bit that goes out is released
        tsti r0, 1
        bz first
        swap r1, r1
first:  or r1, r3
        mov osr, r1
        ldi r4, 8
        call ack_lo
        out SDA, msb                ; first bit goes out as our acknowledge clock falls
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
picked: ldi r4, 1
        call answer
        tsti isr, 1
        bnz idle                    ; refused: nothing went out at the fall, what is left in osr is ones
        ldi r4, 8
        jmp transmit

; r2 = address of the word of register r0
word:   shr r2, r0
        addi r2, REGISTERS - 256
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
        bz ans_ref                  ; refused
        in SDA, msb                 ; the two differed
        tsti isr, 1
        bnz ans_ref
answered:
        or r1, r3
        mov osr, r1
        ldi r1, 0                   ; fell returns isr = 0 (acknowledged)
        jmp fl_loop
ans_ref:
        ldi r1, 1                   ; fell returns isr = 1 (refused)
        jmp fh_loop

; Receives a byte into isr.
byte:   ldi isr, 0
        not osr, isr
        ldi r4, 8
; r4 bits: drives SDA from osr after each fall of SCL, the last one too, and reads it into isr.
bits:   out SDA, msb
rest:   mov r1, isr
        shl r1, r1
r_wait: waitp SCL, 1
        tstp SCL, 1
        bz r_wait
        in SDA, msb
        in SDA, msb
        in SDA, msb
        andi isr, 7
        cmpi isr, 7
        bz r_one
        cmpi isr, 3
        bn fl_loop
        cmpi isr, 4
        bz fl_loop
r_one:  addi r1, 1
fh_loop:                            ; a fall of SDA would be a START
        tstp SCL, 1
        bz fh_scl
        tstp SDA, 1
        bnz fh_loop
        in SCL, msb                 ; SCL#1, SCL#2, SDA#2, SCL#3
        in SCL, msb
        in SDA, msb
        in SCL, msb
        andi isr, 0x0F
        bz fell                     ; SCL fell with SDA low
        cmpi isr, 0x0D
        bz started                  ; clean START
        tsti isr, 2
        bnz fh_loop                 ; low spike on SDA
        cmpi isr, 5
        bn fell                     ; high spike on SCL while SCL is low
        cmpi isr, 8
        bz fell
        jmp started                 ; START with one low spike on SCL
fh_scl: tstp SCL, 0                 ; high again: a low spike on SCL
        bz fh_spike
fell:   out SDA, msb                ; drive SDA first so tVD;DAT stays below 900 ns with a 300 ns rise
        mov isr, r1
        djnz r4, rest
        ret
fh_spike:                           ; low spike on SCL: SDA may have fallen right before it
        in SDA, msb
        in SCL, msb
        in SDA, msb
        in SCL, msb
        andi isr, 0x0F
        cmpi isr, 5
        bnz fh_loop
        jmp started

fl_loop:                            ; a rise of SDA would be a STOP
        tstp SCL, 1
        bz fl_scl
        tstp SDA, 0
        bnz fl_loop
        in SCL, msb                 ; SCL#1, SCL#2
        in SCL, msb
        tsti isr, 3
        bz fell                     ; SCL fell (fast path keeps tSU;DAT well above 100 ns)
        in SDA, msb                 ; SDA#2, SCL#3
        in SCL, msb
        andi isr, 0x0F
        cmpi isr, 0x0F
        bz flush_stop               ; clean STOP
        tsti isr, 2
        bz fl_loop                  ; low spike on SDA
        tsti isr, 1
        bnz flush_stop              ; >= 2 of 3 SCL reads high (0111, 1011): STOP
        cmpi isr, 0x0E
        bz flush_stop               ; SCL = (1, 1, 0), SDA = 1: STOP with low spike on SCL#3
        jmp fell                    ; high spike on SCL while SCL is low (0110 or 1010)
fl_scl: tstp SCL, 0                 ; high again: a low spike on SCL
        bnz fell
        in SDA, msb                 ; low spike on SCL: SDA may have risen right before it
        in SCL, msb
        in SDA, msb
        in SCL, msb
        andi isr, 0x0F
        cmpi isr, 0x0F
        bnz fl_loop
        jmp flush_stop
