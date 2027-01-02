; A device that is a shift register: the host writes the word to send, the controller of the bus clocks it out, and
; what came in meanwhile goes to a table. NES gamepad, SSI encoder, AD7920 converter, MAX7219 display. Line unit:
; shift.v, or max7219.v for the display, which move the bits; this thread only loads words.
;
; MODE 0: a select or latch pin ends each word. MODE 1: there is none, and a word ends when the clock has been quiet
; for TM clocks of the chip (the monoflop of SSI). The word is then loaded at the first edge of the clock, so that the
; value is the newest: TXD is written 20 to 30 clocks after that edge. A controller may stop in the middle of a word:
; what is left of it is dropped after the same quiet time.
;
; The host changes a value of two words without a tear: it writes the pair that is not in use and then SLOT.
.equ MODE, 0
.equ TXC, 1             ; of the first word
.equ TXC2, 2            ; of the second, 0 = there is none (MODE 1 only)
.equ TM, 3
.equ IDLE, 4            ; MODE 1: TXC while nothing happens, the level of the line
.equ SLOT, 5            ; address of the word to send, and the second one after it
.equ FRAMES, 6
.equ LAST, 7            ; the last 16 bits that came in
.equ CTRL, 12           ; MODE 1: CTRL of the line unit
.equ TABLE, 16          ; 16 words: a word that came in is stored at its bits 11:8, its low byte

        ldi   r4, 0
        own   r4, r4
        ld    r0, [r4+MODE]
        cmpi  r0, 0
        bnz   quiet

        ld    r0, [r4+TXC]          ; MODE 0: its words have up to 16 bits
        st    r0, LU.TXC
        ld    r5, [r4+SLOT]
        ld    r0, [r5]
        st    r0, LU.TXD
        teste LU.EV0                ; drop any old selection end from before a stop
armed:  waite LU.EV0                ; the end of the selection
        ld    r1, LU.RXS            ; first these: the next selection may be coming
        ld    r5, [r4+SLOT]
        ld    r0, [r5]
        st    r0, LU.TXD
        ld    r0, LU.RXD            ; only so that the receiver is free
        st    r1, [r4+LAST]
        swap  r2, r1
        andi  r2, 0x0F
        add   r2, r4
        andi  r1, 0xFF
        st    r1, [r2+TABLE]
        ld    r0, [r4+FRAMES]
        addi  r0, 1
        st    r0, [r4+FRAMES]
        jmp   armed

quiet:  ld    r3, [r4+TM]
        ld    r2, [r4+CTRL]
rest:   ld    r0, [r4+IDLE]
        st    r0, LU.TXC
        ld    r1, [r4+TXC]
        teste LU.EV1
        waite LU.EV1                ; the first edge of the clock
        ld    r5, [r4+SLOT]
        st    r1, LU.TXC
        ld    r0, [r5]
        st    r0, LU.TXD
        ld    r0, [r4+TXC2]
        cmpi  r0, 0
        bz    hold
        st    r0, LU.TXC
        ld    r0, [r5+1]
        st    r0, LU.TXD
hold:   sync  r3
        waite LU.EV1, to
        bnz   hold                  ; one more edge: not quiet yet
        ldi   r0, 0x80              ; the line unit off but its eFPGA, and on again: the rest of a word is gone
        st    r0, LU.CTRL
        ld    r0, [r4+FRAMES]
        addi  r0, 1
        st    r0, [r4+FRAMES]
        st    r2, LU.CTRL
        jmp   rest
