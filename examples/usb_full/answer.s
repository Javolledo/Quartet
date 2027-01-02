; USB full speed, thread 2 of 3: sends. The receiver writes the first word of an answer to IN, and this thread the rest.
; After data of the USB host it checks the CRC and answers alone. usb_tx.v does NRZI, stuffing and the end of the packet.

; ---- page of the receiver, from r4 on. The same numbers as in receive.s
.equ IN1_FIRST, 5
.equ IN1_STOP, 7
.equ IN1_PID, 8
.equ IN0_AT, 12
.equ IN0_BYTES, 13
.equ IN_WR, 16
.equ IN_RD, 17
.equ JOB, 20
.equ HAND, 21
; ---- own page
.equ RECEIVER, 0                ; address of the page of the receiver
.equ GOOD, 1
.equ GOOD_LONG, 2
.equ TXC_SYNC, 3
.equ TXC_WORD, 4
.equ TXC_BYTE, 5
.equ TXC_CRC, 6
.equ TXC_EOP, 7
.equ W_NAK, 8
.equ FLIP, 9
.equ TXC_LONG, 10              ; SYNC and PID that only go out after a packet with a stretched bit
; longest wait for the end: 18 bits, a packet of 64 bytes and its stuffing. And for the CRC of SETUP
.equ T_DATA, 11
.equ T_CRC, 90
.equ W_ACK, 12
.equ IN_BUF, 64                 ; 2 buffers of 64 words, 32 of them for data. The last word: bytes
.equ BUF_MASK, 63

; r1, r2: address and bytes of the next data of endpoint 1, ready since the last job. r3, r5: good CRC. r6: TXC_WORD
; r4: page of the receiver

        teste MAIL0 | MAIL1     ; drop any old request from before a stop
        ld    r4, [RECEIVER]
        ld    r3, [GOOD]
        ld    r5, [GOOD_LONG]
        ld    r6, [TXC_WORD]
        jmp   fresh

idle:   waite MAIL0 | MAIL1, get
        tsti  r7, 1
        bz    data0
        tsti  r7, 2
        bnz   send
        ld    r0, [r4+JOB]
        jr    r0

; ---- job: a handshake for the data that comes now
arm:    ld    r7, [T_DATA]
        sync  r7
        ld    r0, [r4+HAND]
        ld    r6, [TXC_SYNC]
        ld    r7, [TXC_LONG]    ; now, because in that case there is no time left later
        st    r7, LU.TXC
        teste LUX.EV0           ; the end of the token
        jmp   hear
; ---- job: the same for SETUP, when 8 bytes have come. In a packet that is too short, 1 or 2 of them are its CRC
setup:  ld    r0, [W_ACK]
        ld    r6, [TXC_SYNC]
        ld    r7, [TXC_LONG]
        teste LUX.EV0           ; the end of the token, or of 6 or 7 bytes. 3 instructions later could be that of 8
        st    r7, LU.TXC
        ldi   r7, T_CRC
        sync  r7
hear:   waite LUX.EV0, to
        ld    r7, LUX.CRCH
        cmp   r7, r3
        bz    exact
        cmp   r7, r5
        bz    reply
        st    r6, LU.TXC        ; damaged, no data, or a SETUP that had ended: no answer
        ld    r6, [TXC_WORD]
        jmp   idle
exact:  st    r6, LU.TXC
reply:  st    r0, LU.TXD
        ld    r6, [TXC_WORD]
; ---- job: the end of a packet
end:    waite LU.TXE
        ld    r7, [TXC_EOP]
        st    r7, LU.TXC
        ldi   r7, 0b100         ; two bits low, and J
        st    r7, LU.TXD
        ld    r7, [TXC_SYNC]    ; ready for the next first word
        st    r7, LU.TXC

; ---- what the next IN of endpoint 1 gets
fresh:  ld    r7, [r4+IN1_STOP]
        or    r7, r7
        bnz   set
        ld    r1, [r4+IN_RD]
        ld    r7, [r4+IN_WR]
        cmp   r1, r7
        bz    empty
        ld    r7, [r4+IN1_PID]
set:    st    r7, [r4+IN1_FIRST]
where:  andi  r1, 1
        swap  r1, r1
        shr   r1, r1
        shr   r1, r1
        addi  r1, IN_BUF
        own   r1, r1
        ld    r2, [r1+BUF_MASK]
        jmp   idle
empty:  ld    r7, [W_NAK]
        jmp   set

; ---- job: the USB host has the data of endpoint 1. The next token can come 2 bits later, so the first word goes first
acked:  ld    r1, [r4+IN_RD]
        addi  r1, 1
        st    r1, [r4+IN_RD]
        ld    r7, [r4+IN1_PID]
        ld    r2, [FLIP]
        xor   r7, r2
        st    r7, [r4+IN1_PID]
        ld    r2, [r4+IN_WR]
        cmp   r1, r2
        bz    empty
        jmp   set

; ---- data. r1 address, r2 bytes
data0:  ld    r1, [r4+IN0_AT]
        ld    r2, [r4+IN0_BYTES]
send:   addi  r2, -2
        bn    tail
        st    r6, LU.TXC
word:   waite LU.TXE
        ld    r7, [r1]
        st    r7, LU.TXD
        addi  r1, 1
        addi  r2, -2
        bnn   word
tail:   tsti  r2, 1
        bz    crc
        ld    r7, [TXC_BYTE]
        st    r7, LU.TXC
        waite LU.TXE
        ld    r7, [r1]
        st    r7, LU.TXD
crc:    ld    r7, [TXC_CRC]
        st    r7, LU.TXC
        waite LU.TXE
        st    r7, LU.TXD
        jmp   end
