; An SMBus device with packet error code, up to 100 kHz: 128 commands, each a word. Read Word and Write Word with PEC,
; and Read Byte of the low half. A write is stored only if its PEC is right; else the PEC byte is not acknowledged.
; The CRC-8 (x^8 + x^2 + x + 1) of the whole message is computed here, so a device can change its words at any time.
; One thread, no line unit. At 100 kHz a bit is 600 clocks, and the CRC of a byte takes 250: no clock stretching.
; If SCL stays low for more than 25 ms, the device lets go of SDA and waits for a START (SMBus 3.3.1, 4.2.2).
;
; r0 scratch, r1 byte, r2 CRC in the high byte, r3 bit count, r4 command, r5 return address, r6 byte to send, r7 return
; address of `up` and scratch
.pin SDA, uio0
.pin SCL, uio1
.equ ADDRESS, 0         ; host: address of 7 bits, shifted left once
.equ WRITES, 1          ; words stored
.equ BAD, 2             ; writes refused for their PEC
.equ LO, 3
.equ RET, 4
.equ HELD, 24           ; units of 65536 clocks, 1.09 ms: 23 to 24 of them are 25.1 to 26.2 ms. The limit is 25 to 35
.equ REGS, 128          ; 128 words

idle:   hi    SDA
        waitp SDA, 1
        waitp SDA, 0
        tstp  SCL, 1
        bz    idle                  ; data, not a START
        ldi   r2, 0
        ldi   r4, 0                 ; a read without a command gets command 0
        waitp SCL, 0
        jal   r5, rxbyte
        ld    r0, [ADDRESS]
        cmp   r1, r0
        bnz   idle
        jal   r5, ack
        jal   r5, rxbyte            ; command
        mov   r4, r1
        tsti  r4, 0x80
        bnz   idle                  ; there is no such command
        jal   r5, ack
        jal   r5, rxbyte            ; a repeated START leaves from here to `again`
        st    r1, [LO]
        jal   r5, ack
        jal   r5, rxbyte            ; high half
        mov   r6, r1
        swap  r6, r6
        ld    r0, [LO]
        or    r6, r0
        jal   r5, ack
        swap  r0, r2                ; the CRC of all that came before the PEC
        andi  r0, 0xFF
        st    r0, [LO]
        jal   r5, rxbyte            ; PEC
        ld    r0, [LO]
        cmp   r1, r0
        bnz   refused
        jal   r5, ack
        ldi   r0, REGS
        own   r0, r0
        add   r0, r4
        st    r6, [r0]
        ld    r0, [WRITES]
        addi  r0, 1
        st    r0, [WRITES]
        jmp   idle
refused:
        ld    r0, [BAD]
        addi  r0, 1
        st    r0, [BAD]
        jmp   idle

; A repeated START: address with read or write.
again:  waitp SCL, 0
        jal   r5, rxbyte
        ld    r0, [ADDRESS]
        addi  r0, 1
        cmp   r1, r0
        bnz   idle
        jal   r5, ack
        ldi   r0, REGS
        own   r0, r0
        add   r0, r4
        ld    r4, [r0]              ; the word, both halves from one moment
        mov   r6, r4
        swap  r6, r6                ; low half first
        jal   r5, txbyte
        mov   r6, r4
        jal   r5, txbyte
        mov   r6, r2                ; the PEC is the CRC, in the high byte already
        jal   r5, txbyte
        jmp   idle

; Eight bits into r1, most significant first, and back to r5 when the clock of the last one has fallen. A change of
; SDA while SCL is high leaves the routine: a STOP or a repeated START.
rxbyte: ldi   r1, 0
        ldi   r3, 8
rbit:   jal   r7, up
        tstp  SDA, 1
        bz    low                   ; bz: it is low
high:   tstp  SCL, 1
        bz    got1
        tstp  SDA, 1
        bnz   high
        tstp  SCL, 1                ; SDA fell: a START only if SCL is still high
        bnz   again
got1:   shl   r1, r1
        addi  r1, 1
        djnz  r3, rbit
        jr    r5
low:    tstp  SCL, 1
        bz    got0
        tstp  SDA, 0
        bnz   low
        tstp  SCL, 1
        bnz   idle                  ; SDA rose with SCL high: STOP
got0:   shl   r1, r1
        djnz  r3, rbit
        jr    r5

; Acknowledges the byte r1 and adds it to the CRC meanwhile.
ack:    nop                         ; 300 ns of hold time after the fall of SCL
        nop
        lo    SDA
        swap  r0, r1
        xor   r2, r0
        jal   r3, shift8
        jal   r7, up
        waitp SCL, 0
        nop
        nop
        hi    SDA
        jr    r5

; Sends the high byte of r6, adds it to the CRC and reads the answer. Ends the message if there is no acknowledge.
txbyte: swap  r1, r6
        andi  r1, 0xFF              ; the byte, for the CRC
        ldi   r3, 8
tbit:   nop
        out   SDA, msb
        jal   r7, up
        waitp SCL, 0
        djnz  r3, tbit
        nop
        nop
        hi    SDA
        swap  r0, r1
        xor   r2, r0
        jal   r3, shift8
        jal   r7, up
        tstp  SDA, 0
        bz    idle                  ; not acknowledged: the controller has all that it wants
        waitp SCL, 0
        jr    r5

; Waits until SCL is high and goes back to r7, or to `idle` if it was low for too long. Uses r0.
up:     st    r7, [RET]
        ld    r7, SYS.TIMEH
        addi  r7, HELD
held:   tstp  SCL, 1
        bnz   risen                 ; bnz: it is high
        ld    r0, SYS.TIMEH
        cmp   r0, r7
        bnz   held
        jmp   idle
risen:  ld    r7, [RET]
        jr    r7

; Eight steps of the CRC in r2. Uses r0 and r7, returns to r3.
shift8: ldi   r7, 0
        ldih  r7, 0x07              ; the polynomial
        ldi   r0, 8
sloop:  or    r2, r2
        bn    stop1
        shl   r2, r2
        jmp   snext
stop1:  shl   r2, r2
        xor   r2, r7
snext:  addi  r0, -1
        bnz   sloop
        jr    r3
