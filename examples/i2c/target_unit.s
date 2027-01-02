; I2C target on one thread and a line unit with target_unit.v: the same sensor as target.s, up to 1 Mbit/s.
;
; The line unit drives SDA, always while SCL is low, and reports START and STOP. The thread works byte by byte and
; never stretches. A byte that is sent is queued before the controller has acknowledged the one before; the line unit
; holds it back if the answer is no.
;
; The registers are words, the even one in the high byte. A word is read once, when its high byte is queued, and
; written once, when its low byte is in: two bytes of one value never come from two different writes.
.pin SCL, uio1

.equ ADDRESS, 0             ; host: own address, 7 bits
.equ SNAP, 1                ; thread: the word that is being sent
.equ HELD, 2                ; thread: 0x100 | high byte of a write, until its low byte comes
.equ COUNT, 3               ; thread: bytes that the controller has written into registers
.equ REGISTERS, 128         ; 128 words

.equ LISTEN, 0x07C5         ; CTRL: only START and STOP
.equ BYTES, 0x07C7          ; CTRL: bytes of eight bits are received
.equ NINES, 0x08C7          ; CTRL: while sending, nine bits: the last one is the answer of the controller
.equ ACKNOWLEDGE, 0x10      ; TXC: one bit, tag 1
.equ DATA, 0x28             ; TXC: nine bits, tag 2
.equ TXE, 1
.equ RXF, 2
.equ START, 4

; r0 register number, r1 scratch, r2 word address, r3 own address byte, r4 zero, r5 return address,
; r6 next byte to send, r7 flags and received byte
        ldi r0, 0                   ; a read before any write starts at register 0
        st r0, [HELD]               ; RUN keeps the page, but the old write cannot continue
        ldi r4, 0
        li r1, LISTEN - 1           ; TXEN off: drop the byte and the one queued behind it
        st r1, LU.CTRL
        teste LU.EV0 | LU.EV1       ; a START seen while stopped need not be at the address any more

idle:   li r1, LISTEN
        st r1, LU.CTRL
sleep:  waite LU.EV0 | LU.EV1, get
        tsti r7, START
        bz sleep

started:
        li r1, BYTES
        st r1, LU.CTRL
addressed:                          ; bytes are being received already
        teste LU.RXF                ; a byte that was cut off may have left its flag
        ld r1, LU.RXD
        ldi r1, ACKNOWLEDGE
        st r1, LU.TXC
        ld r3, [ADDRESS]
        shl r3, r3
        shr r2, r0                  ; a read has no time to fetch its first byte after the address: do it now
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
        ld r1, [r2]
        st r1, [SNAP]
        call fetch
        addi r0, -1
        andi r0, 0xFF
        waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        ld r1, LU.RXD
        xor r1, r3
        andi r1, 0xFE
        bnz idle
        st r4, LU.TXD               ; acknowledge: the line unit drives it while SCL is low
        ld r1, LU.RXD
        tsti r1, 1
        bnz sending

        st r4, [HELD]
        call byte
        mov r0, r7                  ; the register number
store:  call byte
        tsti r0, 1
        bnz odd
        mov r1, r7
        ldih r1, 1
        st r1, [HELD]
        jmp stored
odd:    shr r2, r0
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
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
merge:  or r1, r7
        st r1, [r2]
        st r4, [HELD]
stored: addi r0, 1
        andi r0, 0xFF
        ld r1, [COUNT]
        addi r1, 1
        st r1, [COUNT]
        jmp store

; Receives a byte into r7 and acknowledges it. The byte counts when its eighth clock has ended: until then that clock
; can turn out to be the one of a START or a STOP, so the events are read in turn with the wire. The next START may
; follow a STOP after 500 ns.
byte:   waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        st r4, LU.TXD
eighth: tstp SCL, 0
        bnz low
        teste LU.EV0 | LU.EV1, get
        bz eighth
        jmp condition
low:    tstp SCL, 0                 ; a second look: a spike is over by now
        bz eighth
        teste LU.EV0 | LU.EV1, get
        bnz condition
        ld r7, LU.RXD
        ret

; The address was acknowledged. Everything that does not drive the wire is set up while its eighth clock ends.
sending:
        ldi r1, DATA
        st r1, LU.TXC
        teste LU.TXE                ; the acknowledge has been loaded: the next one is the load of this byte
        waitp SCL, 0                ; a START in the direction bit may already have ended
        waitp SCL, 0
        teste LU.EV0 | LU.EV1, get
        bnz condition
        st r6, LU.TXD
        li r1, NINES                ; only now: a START would need eight from the first rise of SCL
        st r1, LU.CTRL
        addi r0, 1
        andi r0, 0xFF
; The size of a word is taken with its first bit. Nine is set only until then: after a START at any later time, bytes
; of eight are on already, however busy the thread is.
sized:  ld r1, LU.STAT              ; 11:8: bits of the word so far
        swap r1, r1
        andi r1, 15
        bnz taken
        teste LU.EV0 | LU.EV1, get  ; a STOP may still come in the clock of the answer
        bz sized
        jmp condition
taken:  li r1, BYTES
        st r1, LU.CTRL
send:   call fetch
        waite LU.TXE | LU.EV0 | LU.EV1, get
        cmpi r7, TXE
        bnz condition
        st r6, LU.TXD
        waite LU.RXF | LU.EV0 | LU.EV1, get
        cmpi r7, RXF
        bnz condition
        ld r1, LU.RXD
        tsti r1, 1
        bnz refused
        li r1, NINES                ; acknowledged: before the first clock of the next byte
        st r1, LU.CTRL
        jmp sized
refused:
        addi r0, -1                 ; the byte that was queued has not been sent
        andi r0, 0xFF
        jmp stopped

; r6 = the byte of register r0 followed by a 1, and r0 goes to the next one
fetch:  tsti r0, 1
        bnz low_byte
        shr r2, r0
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
        ld r1, [r2]
        st r1, [SNAP]
        swap r6, r1
        jmp picked
low_byte:
        ld r6, [SNAP]
picked: andi r6, 0xFF
        shl r6, r6
        addi r6, 1
        addi r0, 1
        andi r0, 0xFF
        ret

; r7: the flags found. A high byte that waits for its low byte is written now.
condition:
        li r1, BYTES                ; first: after a START the first rise of SCL may be 760 ns away
        st r1, LU.CTRL
        ld r1, LU.RXD               ; a byte that was cut off may be there: unread, the next one would be an overrun
        ld r1, [HELD]
        cmpi r1, 0
        bz held_done
        shr r2, r0
        addi r2, 127
        addi r2, REGISTERS - 127
        own r2, r2
        swap r1, r1
        addi r1, -1
        ld r5, [r2]
        andi r5, 0xFF
        or r1, r5
        st r1, [r2]
        st r4, [HELD]
held_done:
        tsti r7, START
        bnz addressed
; After a STOP or a refused byte, bytes stay switched on, so that nothing is left to do but to wait for the START: it
; may be 500 ns after a STOP, and the first rise of SCL 760 ns after it.
stopped:
        waite LU.RXF | LU.EV0 | LU.EV1, get
        tsti r7, START
        bnz addressed
        ld r1, LU.RXD               ; clocks without a START, as a controller makes to free a bus: not read, an overrun
        jmp stopped
