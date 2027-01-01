; One FlexRay channel with flexray.v: it sends the frame of the host, receives what comes, and checks the CRC of the
; frame in the line unit. Words of 10 bits carry the byte start sequences. One thread and one line unit.
.equ CMD, 0             ; host: words to send; the thread clears it when they are on the wire
.equ RXN, 1             ; thread: bytes of the last good frame
.equ GOOD, 2
.equ BAD, 3             ; thread: frames with a wrong CRC, length or end
.equ CTRL_ON, 6
.equ RX, 16             ; 120 words
.equ TX, 136            ; 120 words

; r2 where the next byte goes, r3 bytes so far, r7 the event that ended the bytes
start:  ldi   r0, 0
        st    r0, LU.CTRL
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        teste LU.RXF | LU.EV0 | LU.EV1 | LU.TXE
clear:  st    r0, LU.CRCL               ; the CRC starts again from its seed
fresh:  ldi   r2, RX
        own   r2, r2
        ldi   r3, 0
loop:   teste LU.RXF
        bz    quiet
        ld    r0, LU.RXD
        cmpi  r3, 120
        bn    keep
        jmp   loop
keep:   st    r0, [r2]
        addi  r2, 1
        addi  r3, 1
        jmp   loop
quiet:  teste LU.EV0 | LU.EV1, get      ; the frame end sequence, or an error in its place
        bnz   ended
        ld    r1, [CMD]
        cmpi  r1, 0
        bz    loop
        call  send
        ldi   r0, 0
        st    r0, [CMD]
        jmp   clear

ended:  cmpi  r3, 0
        bz    empty
        ld    r4, LU.CRCH
        ld    r0, LU.CRCL
        st    r0, LU.CRCL               ; the seed again, and at once: the next frame can be near
        or    r4, r0
        teste LU.RXF                    ; the last byte, if it is not taken yet
        bz    check
        ld    r0, LU.RXD
        addi  r3, 1
        cmpi  r3, 121
        bnn   check                     ; no room: the length will not match
        st    r0, [r2]
check:  tsti  r7, 4                     ; without EV0: bytes that no frame end sequence follows
        bz    wrong
        ld    r0, [18]                  ; RX + 2: the length in words of the payload, and one more bit
        andi  r0, 0xFE
        addi  r0, 8                     ; 5 of header and 3 of CRC
        cmp   r0, r3
        bnz   wrong
        cmpi  r4, 0
        bnz   wrong
        st    r3, [RXN]
        ld    r0, [GOOD]
        addi  r0, 1
        st    r0, [GOOD]
        jmp   fresh
wrong:  ldi   r0, 0                     ; the buffer no longer holds the last good frame
        st    r0, [RXN]
        ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   fresh
empty:  teste LU.RXF                    ; no byte: the trailing sequence of a dynamic frame, a symbol or the idle bus
        bz    loop                      ; and the CRC is not touched: the next frame can have begun
        ld    r0, LU.RXD
        st    r0, LU.CRCL
        jmp   wrong

; r1 words from the transmit buffer, between the start and the end of a frame
send:   teste LU.TXE
        ldi   r0, 5                     ; six bits: five of transmit start sequence and the frame start sequence
        st    r0, LU.TXC
        ldi   r0, 1
        st    r0, LU.TXD
        waite LU.TXE
        ldi   r0, 9
        st    r0, LU.TXC
        ldi   r2, TX
        own   r2, r2
word:   ld    r0, [r2]
        st    r0, LU.TXD
        addi  r2, 1
        waite LU.TXE
        djnz  r1, word
        ldi   r0, 1                     ; two bits: the frame end sequence
        st    r0, LU.TXC
        st    r0, LU.TXD
        waite LU.TXE
sent:   ld    r0, LU.STAT
        tsti  r0, 1
        bnz   sent
        ret
