; One FlexRay channel with flexray.v: it sends the frame of the host, receives what comes, and checks both CRCs, the
; length and the end of it. Every byte travels with its lowest bit in the place of the first one on the wire, so it is
; turned round in memory. A word that comes has the byte and the two bits behind it: 01 if another byte follows, 10 at
; the end of a frame. At 10 Mbit/s there are 15 instructions for each word. One thread and one line unit.
.equ CMD, 0             ; host: pairs of bytes to send; the thread clears it when they are on the wire
.equ RXN, 1             ; thread: bytes of the last good frame
.equ GOOD, 2
.equ BAD, 3             ; thread: frames with a wrong CRC, length, start of a byte or end
.equ CTRL_ON, 4
.equ SEED, 5            ; of the CRC of the header, three zeros before its first bit
.equ STEP, 8            ; 16 words: four steps of that CRC
.equ TURN, 24           ; 16 words: a nibble turned round, in bits 7 to 4
.equ RX, 40             ; 120 words
.equ TX, 160            ; 60 words of two bytes, the low one first
.equ MORE, 0x100        ; the two bits behind a byte that is not the last

; r2 where the next byte goes, r3 the end of the buffer, r4 MORE, r5 takes the page and the low nibble, r6 the
; CRC of the header
start:  ldi   r0, 0
        st    r0, LU.CTRL
        ld    r0, LU.RXD
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        teste LU.RXF | LU.TXE
        li    r4, MORE
        li    r5, 0xFF0F
clear:  st    r0, LU.CRCL               ; the CRC starts again from its seed
fresh:  ldi   r2, RX + 5
        own   r2, r2
        ldi   r3, RX + 120
        own   r3, r3
idle:   teste LU.RXF
        bz    quiet
        ld    r0, LU.RXD
        xor   r0, r4                    ; now less than MORE if another byte follows
        st    r0, [RX]
        cmp   r0, r4
        bnn   broken
        mov   r6, r0
        andi  r6, 0xF8                  ; the first three bits are not in the CRC of the header
        ld    r1, [SEED]
        xor   r6, r1
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
; The CRC of a byte has to wait until the next one is taken: the receiver keeps only one.
        waite LU.RXF
        ld    r0, LU.RXD
        xor   r0, r4
        st    r0, [RX+1]
        cmp   r0, r4
        bnn   broken
        mov   r7, r0
        waite LU.RXF
        ld    r0, LU.RXD
        xor   r0, r4
        st    r0, [RX+2]
        cmp   r0, r4
        bnn   broken
        xor   r6, r7
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
        waite LU.RXF
        ld    r0, LU.RXD
        xor   r0, r4
        st    r0, [RX+3]
        cmp   r0, r4
        bnn   broken
        ld    r1, [RX+2]
        xor   r6, r1
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
        own   r1, r6
        and   r1, r5
        ld    r1, [r1+STEP]
        ror4  r6, r6
        xor   r6, r1
        waite LU.RXF
        ld    r0, LU.RXD
        xor   r0, r4
        st    r0, [RX+4]
        cmp   r0, r4
        bnn   broken
        ld    r1, [RX+3]
        xor   r6, r1
        mov   r1, r0
        andi  r1, 3
        swap  r1, r1
        xor   r6, r1                    ; 0 if the header is right
loop:   waite LU.RXF
        ld    r0, LU.RXD
        xor   r0, r4
        cmp   r2, r3
        bnn   full                      ; no room: the length will not match
        st    r0, [r2]
full:   addi  r2, 1
        cmp   r0, r4
        bn    loop

        ld    r1, LU.CRCH
        ld    r3, LU.CRCL
        st    r3, LU.CRCL               ; the seed again, and at once: the next frame can be near
        or    r1, r3
        or    r1, r6
        bnz   wrong
        swap  r0, r0
        andi  r0, 3
        cmpi  r0, 3                     ; 10, with MORE taken away
        bnz   wrong
        ld    r0, [RX+2]                ; the length of the payload in words, and one more bit
        own   r1, r0
        and   r1, r5
        ld    r1, [r1+TURN]
        ror4  r0, r0
        own   r0, r0
        and   r0, r5
        ld    r0, [r0+TURN]
        ror4  r0, r0
        or    r1, r0
        andi  r1, 0xFE
        addi  r1, 8                     ; 5 of header and 3 of CRC
        mov   r3, r1
        ldi   r0, RX
        own   r0, r0
        add   r1, r0
        cmp   r1, r2
        bnz   wrong
        st    r3, [RXN]
        ld    r0, [GOOD]
        addi  r0, 1
        st    r0, [GOOD]
        jmp   fresh
broken: st    r0, LU.CRCL
wrong:  ldi   r0, 0                     ; the buffer no longer holds the last good frame
        st    r0, [RXN]
        ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   fresh

quiet:  ld    r1, [CMD]
        cmpi  r1, 0
        bz    idle
        teste LU.TXE
        ldi   r2, TX
        own   r2, r2
        ld    r3, [r2]
        mov   r0, r3
        andi  r0, 0xFF
        shl   r0, r0
        shl   r0, r0
        addi  r0, 1                     ; the byte start sequence, 1 0, before the byte
        ldi   r7, 5                     ; six bits: five of transmit start sequence and the frame start sequence
        st    r7, LU.TXC
        ldi   r7, 0x20
        st    r7, LU.TXD
        waite LU.TXE
        ldi   r7, 9
        st    r7, LU.TXC
        jmp   low
pair:   ld    r3, [r2]
        mov   r0, r3
        andi  r0, 0xFF
        shl   r0, r0
        shl   r0, r0
        addi  r0, 1
low:    st    r0, LU.TXD
        addi  r2, 1
        swap  r0, r3
        andi  r0, 0xFF
        shl   r0, r0
        shl   r0, r0
        addi  r0, 1
        waite LU.TXE
        st    r0, LU.TXD
        waite LU.TXE
        djnz  r1, pair
        ldi   r0, 1                     ; two bits: the frame end sequence
        st    r0, LU.TXC
        ldi   r0, 2
        st    r0, LU.TXD
        waite LU.TXE
sent:   ld    r0, LU.STAT
        tsti  r0, 1
        bnz   sent
        ldi   r0, 0
        st    r0, [CMD]
        jmp   clear
