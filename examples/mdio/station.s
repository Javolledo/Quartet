; MDIO station (STA), clauses 22 and 45. Line unit: see station.v. MSB first, words of 16 bits are received.
;
; Page:  [0] COUNT   frames to send. Not 0 while there is work; the thread clears it at the end and raises its event 0
;        [1] CUT     1: the thread was stopped in the middle of a frame
;        [8..]       two words for each frame: start, opcode, addresses and turnaround, and then the data.
;                    They are replaced by what was on the wire, also in a write.

.equ COUNT, 0
.equ CUT, 1
.equ FRAMES, 8

.equ DRIVE, 0x10            ; tag 0
.equ TAKE, 0x20             ; tag 1
.equ IS_READ, 0x20          ; the high bit of the opcode, in the high byte of the first word
.equ RELEASED, 0            ; DRIVE only for a planted error: the station does not let go for the answer

.equ CTRL_TX, 0x85          ; FABEN, MSB, TXEN
.equ CTRL_ON, 0x0F87        ; and RXEN, 16 bits

; The host can stop the thread in the middle of a frame and start it again. The line unit does not stop with it.
        ld    r4, [COUNT]
clean:  ld    r0, LU.STAT           ; no short pulse of MDC: what it has goes out
        tsti  r0, 3
        bnz   clean
        ldi   r0, CTRL_TX
        st    r0, LU.CTRL           ; the receiver forgets a part of a word,
        li    r0, CTRL_ON
        st    r0, LU.CTRL
        ld    r0, LU.RXD            ; and this a whole one
        cmpi  r4, 0
        bz    main
; A PHY may still wait for 32 bits, or send them: 32 clocks with MDIO released. The next preamble is then a whole one.
        ldi   r0, 1
        st    r0, [CUT]
        ldi   r2, 15
        call  send
        call  send
done:   ldi   r0, 0
        st    r0, [COUNT]
        notify 1

main:   waite MAIL0                 ;! old MAIL0: start clears COUNT, so early wake loops back to main
        ld    r4, [COUNT]
        cmpi  r4, 0
        bz    main
        ldi   r0, FRAMES
        own   r0, r0

frame:  li    r3, 0xFFFF            ; the preamble
        ldi   r2, 15 | DRIVE
        call  send
        call  send
        ld    r3, [r0]
        swap  r1, r3
        tsti  r1, IS_READ
        bnz   read
        ldi   r2, 15 | DRIVE | TAKE
        call  send
        ld    r3, [r0+1]
        call  send
        jmp   take
read:   shr   r3, r3
        shr   r3, r3
        ldi   r2, 13 | DRIVE | TAKE
        call  send
        ldi   r2, 1 | TAKE | RELEASED       ; the turnaround: nobody, and then the PHY with a 0
        call  send
        ldi   r2, 15 | TAKE | RELEASED
        call  send
; The last word is on the wire. The first one came before: 16 bits ago or more.
take:   waite LU.RXF
        ld    r1, LU.RXD
        st    r1, [r0]
        waite LU.RXF                ; at the last rise of MDC. The PHY lets go within 300 ns, 18 clocks. The next preamble
        ld    r1, LU.RXD            ; is 15 instructions away.
        st    r1, [r0+1]
        addi  r0, 2
        djnz  r4, frame
        jmp   done

; Gives word r3 with TXC r2 to the line unit, and returns when it has started.
send:   teste LU.TXE
        st    r2, LU.TXC
        st    r3, LU.TXD
        waite LU.TXE
        ret
