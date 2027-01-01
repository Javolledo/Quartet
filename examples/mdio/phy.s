; MDIO PHY (clause 22) and MMD (clause 45) at one address. Line unit: see phy.v.
;
; Page:  +0..31     registers of clause 22
;        +32..63    the variables below
;        +64..191   registers of clause 45, from address BASE on
;        +192..255  the writes of the station, a ring of 16 x (code, register or address, value, -)
;
; The turnaround is the race. At 2.5 MHz a bit is 24 clocks, 6 instructions. After the last address bit rises, MDIO stays
; free for one bit. Then the 0 has to come within 300 ns, and one bit later the data.

.equ PHY, 32
.equ EN22, 33               ; 0: no answer to clause 22
.equ DEVAD, 34              ; 0xFFFF: no answer to clause 45
.equ ADDR, 35               ; address register of the MMD
.equ BASE, 36
.equ SIZE, 37
.equ OFFSET, 38             ; from an address to its word here
.equ HEAD, 39               ; writes put in the ring. Only the thread changes it,
.equ TAIL, 40               ; and only the host this: writes taken
.equ LOST, 41
.equ NOTHING, 42            ; 0
.equ RING, 192

.equ CTRL_STOP, 0xC4        ; FABEN, ALIGN, MSB
.equ CTRL_TX, 0xC5          ; and TXEN
.equ CTRL_ON, 0xCF          ; and RXEN, HUNT. The high byte is the length of the next words, minus one

.equ WAIT_TA, 0x01          ; TXC: two bits with tag 0. Released until the end of the address, and one bit more
.equ ZERO_TA, 0x00          ; one bit with tag 0: the 0 of the turnaround
.equ DATA, 0x1F             ; 16 bits with tag 1
.equ TA_BIT, 0              ; 1 only for a planted error: no 0 in the turnaround

; Bits of the first word without the PHY address: second bit of ST, OP
.equ IS_22, 0x80
.equ IS_READ, 0x40
.equ IS_DATA, 0x20
.equ EV_EV1, 8
.equ EV_RXF, 2

        ldi   r0, CTRL_STOP         ; after a stop: forget what was being sent
        st    r0, LU.CTRL
top:    ldi   r0, CTRL_TX           ; what it still sends goes on. The receiver looks for a preamble
        st    r0, LU.CTRL
        ldi   r0, DATA
        st    r0, LU.TXC            ; tag 1 arms the turnaround again
        ldi   r4, CTRL_ON
        ldih  r4, 7
        st    r4, LU.CTRL
; Here is time for what the race needs: r3 is where the next read of clause 45 finds its data, r2 the address of this PHY.
        ld    r3, [ADDR]
        mov   r1, r3
        ld    r5, [BASE]
        sub   r1, r5
        ld    r5, [OFFSET]
        add   r3, r5
        ld    r5, [SIZE]
        cmp   r1, r5
        bn    exists
        ldi   r3, NOTHING           ; a register that does not exist reads 0
        own   r3, r3
exists: ld    r2, [PHY]
        ld    r0, LU.RXD
        ldih  r4, 4
        waite LU.RXF                ; ST, OP, PHYAD. The first bit of ST was the start
        st    r4, LU.CTRL           ; before the next bit
        ld    r0, LU.RXD
        teste LU.EV1                ; from this preamble. From now on it says that the frame was cut
        xor   r0, r2
        tsti  r0, 0x1F
        bnz   top
        tsti  r0, IS_READ
        bz    write
        cmpi  r0, IS_22 | IS_READ | IS_DATA
        bz    top                   ; no such opcode in clause 22

; Reads
        tsti  r0, IS_22
        bz    read45
        ld    r1, [EN22]
        or    r1, r1
        bz    top
        ldi   r1, WAIT_TA
        st    r1, LU.TXC
        ldi   r1, 3
        st    r1, LU.TXD
        ldi   r1, ZERO_TA
        teste LU.TXE
        st    r1, LU.TXC
        ldi   r1, TA_BIT
        st    r1, LU.TXD
        ldi   r1, DATA
        st    r1, LU.TXC
        waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD
        tsti  r7, EV_EV1
        bnz   top
        own   r1, r1
        ld    r2, [r1]
        jal   r5, data
        jmp   top

read45: ldi   r1, WAIT_TA
        st    r1, LU.TXC
        ldi   r1, 3
        st    r1, LU.TXD
        teste LU.TXE
        ldi   r1, ZERO_TA
        st    r1, LU.TXC
        ldi   r1, TA_BIT
        ld    r2, [r3]
        ld    r3, [DEVAD]
        waite LU.RXF | LU.EV1, get
        ld    r5, LU.RXD            ; after a cut it is still the first word, 0x40 or more: no device either
        cmp   r5, r3
        bnz   top                   ; the two bits that wait end by themselves
        st    r1, LU.TXD
        ldi   r1, DATA
        st    r1, LU.TXC
        jal   r5, data
        cmpi  r0, IS_READ
        bnz   top
        ld    r1, [ADDR]            ; post-read-increment-address. 65535 stays
        addi  r1, 1
        bz    top
        st    r1, [ADDR]
        jmp   top

; Queues r2 when the 0 of the turnaround starts. Returns to r5, or to the top if the frame was cut.
data:   waite LU.TXE | LU.EV1, get
        tsti  r7, EV_EV1
        bnz   top
        st    r2, LU.TXD
        jr    r5                    ;@ to top

; Writes, and the address frame
write:  cmpi  r0, IS_22
        bz    top                   ; no such opcode in clause 22
        ldih  r4, 8
        waite LU.RXF | LU.EV1, get
        st    r4, LU.CTRL           ; two words of 9 bits
        ld    r1, LU.RXD            ; REGAD or DEVAD
        tsti  r7, EV_EV1
        bnz   top
        waite LU.RXF | LU.EV1, get
        ld    r2, LU.RXD            ; the turnaround and seven bits of data
        tsti  r7, EV_EV1
        bnz   top
        shl   r2, r2
        swap  r2, r2
        mov   r3, r2
        andi  r3, 0xFF
        cmpi  r3, 2                 ; the turnaround of a write is 10
        bnz   top
        addi  r2, -2
        waite LU.RXF | LU.EV1, get
        ld    r3, LU.RXD
        tsti  r7, EV_RXF            ; with data of 16 ones both flags can come
        bz    top
        add   r2, r3
        tsti  r0, IS_22
        bz    write45
        ld    r3, [EN22]
        or    r3, r3
        bz    top
        own   r3, r1
        st    r2, [r3]
        jmp   log
write45:
        ld    r3, [DEVAD]
        cmp   r1, r3
        bnz   top
        tsti  r0, IS_DATA
        bnz   data45
        st    r2, [ADDR]
        jmp   top
data45: ld    r1, [ADDR]
        mov   r3, r1
        ld    r5, [BASE]
        sub   r3, r5
        ld    r5, [SIZE]
        cmp   r3, r5
        bnn   log
        ld    r5, [OFFSET]
        add   r5, r1
        st    r2, [r5]

; For the host: code r0, register or address r1, value r2
log:    ld    r3, [HEAD]
        mov   r7, r3
        ld    r5, [TAIL]
        sub   r7, r5
        cmpi  r7, 16
        bz    lost
        shl   r5, r3
        shl   r5, r5
        andi  r5, 0x3F
        ldi   r7, RING
        add   r5, r7
        own   r5, r5
        st    r0, [r5]
        st    r1, [r5+1]
        st    r2, [r5+2]
        addi  r3, 1
        st    r3, [HEAD]            ; after the whole entry
        notify 1
        jmp   top
lost:   ld    r3, [LOST]
        addi  r3, 1
        st    r3, [LOST]
        jmp   top
