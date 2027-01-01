; One end of a Maple bus, with maple.v: it sends the frame of the host, receives what comes, and answers each good frame
; for its address if the host has given an answer. Frames of 117 bytes at most, one byte in each word, the checksum
; last. One thread and one line unit.
.equ CMD, 0             ; host: bytes to send; the thread clears it when they are on the wire
.equ RXN, 1             ; thread: bytes of the last good frame
.equ GOOD, 2            ; thread: good frames
.equ BAD, 3             ; thread: frames with a wrong checksum or length
.equ ANSWER, 4          ; host: bytes of the answer in the transmit buffer, or 0
.equ ADDR, 5            ; the address to which this end answers
.equ CTRL_ON, 6
.equ RX, 16             ; 118 words
.equ TX, 134            ; 118 words

; r2 where the next byte goes, r3 bytes so far, r4 their checksum
start:  ldi   r0, 0
        st    r0, LU.CTRL
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        teste LU.RXF | LU.EV0 | LU.EV1 | LU.TXE
clear:  ldi   r2, RX
        own   r2, r2
        ldi   r3, 0
        ldi   r4, 0
loop:   teste LU.RXF
        bz    quiet
        ld    r0, LU.RXD
        cmpi  r3, 118
        bn    keep
        jmp   loop
keep:   st    r0, [r2]
        addi  r2, 1
        addi  r3, 1
        xor   r4, r0
        jmp   loop
quiet:  teste LU.EV1                    ; a start: forget what was there
        bnz   clear
        teste LU.EV0
        bnz   ended
        ld    r1, [CMD]
        cmpi  r1, 0
        bz    loop
        call  send
        ldi   r0, 0
        st    r0, [CMD]
        jmp   clear

ended:  ld    r0, [RX]                  ; words of data in the first byte
        add   r0, r0
        add   r0, r0
        addi  r0, 5
        cmp   r0, r3
        bnz   wrong
        cmpi  r4, 0
        bnz   wrong
        st    r3, [RXN]
        ld    r0, [GOOD]
        addi  r0, 1
        st    r0, [GOOD]
        ld    r1, [ANSWER]
        cmpi  r1, 0
        bz    clear
        ld    r0, [18]                  ; RX + 2: the destination
        ld    r6, [ADDR]
        cmp   r0, r6
        bnz   clear
        call  send
        jmp   clear
wrong:  ldi   r0, 0                   ; the buffer no longer holds the last good frame
        st    r0, [RXN]
        ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   clear

; r1 bytes from the transmit buffer, with the start and the end patterns
send:   teste LU.TXE
        ldi   r0, 0x58                  ; 9 bits on SDCKB, SDCKA low: A falls and B falls four times
        st    r0, LU.TXC
        ldi   r0, 0x55
        ldi   r6, 1
        swap  r6, r6
        or    r0, r6
        st    r0, LU.TXD
        waite LU.TXE
        ldi   r0, 0x70                  ; 1 bit on both: A rises
        st    r0, LU.TXC
        ldi   r0, 1
        st    r0, LU.TXD
        ldi   r2, TX
        own   r2, r2
byte:   waite LU.TXE
        ldi   r0, 0x07
        st    r0, LU.TXC
        ld    r0, [r2]
        st    r0, LU.TXD
        addi  r2, 1
        addi  r1, -1
        bnz   byte
        waite LU.TXE
        ldi   r0, 0x70                  ; 1 bit on both: a pulse of SDCKB with SDCKA high, which is no bit
        st    r0, LU.TXC
        ldi   r0, 1
        st    r0, LU.TXD
        waite LU.TXE
        ldi   r0, 0x34                  ; 5 bits on SDCKA, SDCKB low: A falls twice
        st    r0, LU.TXC
        ldi   r0, 0x15
        st    r0, LU.TXD
        waite LU.TXE
        ldi   r0, 0x70
        st    r0, LU.TXC
        ldi   r0, 1
        st    r0, LU.TXD
        waite LU.TXE                    ; the last word is on its way
sent:   ld    r0, LU.STAT
        tsti  r0, 1
        bnz   sent
        ret
