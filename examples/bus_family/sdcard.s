; An SD card in SPI mode: CMD0, CMD8, CMD55 + ACMD41, CMD58, CMD13, CMD16, CMD17 (read one block), CMD24 (write one
; block), CMD59 (CRC on or off).
; Line unit: shift.v of this folder, the one of the other devices. The thread works byte by byte: it queues the byte
; of the slot after the one on the wire, and then sleeps. The card of SPI mode answers 0xFF until it is ready, so one
; byte of 0xFF before the response (NCR = 1) is what the standard expects.
;
; A block is 257 words: 512 bytes, the first one high, and its CRC16 as it goes on the wire. The card does not compute
; the CRC of what it sends: the host stores it with the block. It checks the CRC of a block that it receives only after
; CMD59 has asked for it: in SPI mode the CRC is off at the start (SD physical layer 3.01, 7.2.2). A new block goes to a
; third buffer, which takes the place of the old one only if it is accepted. It does so before the host can read the
; whole data response: an accepted block is stored whatever the host does with the select after it (7.2.4). The two busy
; bytes are only there because hosts wait for them.
; It is a card of high capacity. If the first ACMD41 after CMD0 has HCS = 0, the card never gets ready (4.2.3, 7.2.1).
; The CRC7 of the commands is not checked.
;
; r0 byte to queue, r1 byte received, r2 CRC16, r3 counter, r4 address, r5 and r6 return addresses, r7 scratch.
.equ STATE, 0           ; 1 idle, 0 ready
.equ APP, 1             ; CMD55 came
.equ WAITS, 2           ; host: how many times ACMD41 says "still idle"
.equ LEFT, 3
.equ NBLOCKS, 4         ; host: 2
.equ TABLE, 5           ; host: address of block 0, and at 6 of block 1
.equ SCRATCH, 7         ; host: address of the spare buffer
.equ OCR, 8             ; host: 4 bytes, one a word
.equ READS, 12
.equ WRITES, 13
.equ CRC_BAD, 14
.equ CMD, 15
.equ A2, 16
.equ A3, 17
.equ BLOCK, 18          ; place in TABLE of the block in use
.equ HI, 19
.equ CRC_ON, 20         ; 1 after CMD59 with 1. CMD0 puts it back to 0
.equ A0, 21             ; first byte of the argument
.equ ASKED, 22          ; 0 until the first ACMD41 after CMD0, then 1 + its HCS bit (0x40)
.equ EV_SEL, 4          ; LU.EV0: the select rose
.equ BYTE8, 0x17        ; TXC: 8 bits, the next one at each fall of the clock
.equ BYTE4, 0x13        ; the same, 4 bits

        ldi   r3, 0
        st    r3, [APP]
        st    r3, [CRC_ON]
        st    r3, [ASKED]
        ldi   r3, 1
        st    r3, [STATE]

gone:   ldi   r0, BYTE8             ; deselected: what was queued is gone. 0xFF waits for the next selection
        st    r0, LU.TXC
        ld    r1, LU.RXD
        ldi   r0, 0xFF
        st    r0, LU.TXD
        teste LU.TXE | LU.EV0
idle:   ldi   r0, 0xFF
        jal   r5, xchg
        mov   r3, r1
        andi  r3, 0xC0
        cmpi  r3, 0x40              ; start bit 0, transmitter bit 1
        bnz   idle
        andi  r1, 0x3F
        st    r1, [CMD]
        jal   r5, xchg              ; argument
        mov   r3, r1
        st    r1, [A0]
        jal   r5, xchg
        or    r3, r1
        jal   r5, xchg
        or    r3, r1                ; r3: bits 31:8, which must be 0 for a block of this card
        st    r1, [A2]
        jal   r5, xchg
        st    r1, [A3]
        jal   r5, xchg              ; CRC7
        ld    r1, [CMD]
        ld    r4, [APP]
        ldi   r7, 0
        st    r7, [APP]
        cmpi  r1, 0
        bz    cmd0
        cmpi  r1, 8
        bz    cmd8
        cmpi  r1, 55
        bz    cmd55
        cmpi  r1, 58
        bz    cmd58
        cmpi  r1, 59
        bz    cmd59
        cmpi  r1, 13
        bz    cmd13
        cmpi  r1, 16
        bz    r1_only
        cmpi  r1, 17
        bz    cmd17
        cmpi  r1, 24
        bz    cmd24
        cmpi  r1, 41
        bnz   illegal
        cmpi  r4, 0
        bz    illegal               ; ACMD41 without CMD55
        ld    r3, [ASKED]
        cmpi  r3, 0
        bnz   asked                 ; only the first one counts
        ld    r3, [A0]
        andi  r3, 0x40
        addi  r3, 1
        st    r3, [ASKED]
asked:  tsti  r3, 0x40
        bz    r1_only               ; the host does not know high capacity: idle until CMD0
        ld    r3, [LEFT]
        cmpi  r3, 0
        bz    ready
        addi  r3, -1
        st    r3, [LEFT]
        jmp   r1_only
ready:  ldi   r0, 0
        st    r0, [STATE]
        jmp   r1_send
cmd0:   ldi   r0, 1
        st    r0, [STATE]
        ld    r3, [WAITS]
        st    r3, [LEFT]
        ldi   r3, 0
        st    r3, [CRC_ON]
        st    r3, [ASKED]
        jmp   r1_send
cmd13:  ld    r0, [STATE]           ; R2: R1 and a byte of errors, of which this card has none
        jal   r5, xchg
        ldi   r0, 0
        jmp   r1_send
cmd59:  ld    r0, [A3]
        andi  r0, 1
        st    r0, [CRC_ON]
        jmp   r1_only
cmd55:  ldi   r0, 1
        st    r0, [APP]
r1_only:
        ld    r0, [STATE]
r1_send:
        jal   r5, xchg
        jmp   idle
illegal:
        ld    r0, [STATE]
        addi  r0, 4
        jmp   r1_send
param:  ld    r0, [STATE]
        addi  r0, 0x40
        jmp   r1_send
cmd8:   ld    r0, [STATE]           ; R7: R1, 0, 0, the voltage range and the check pattern, echoed
        jal   r5, xchg
        ldi   r0, 0
        jal   r5, xchg
        jal   r5, xchg
        ld    r0, [A2]
        andi  r0, 0x0F
        jal   r5, xchg
        ld    r0, [A3]
        jmp   r1_send
cmd58:  ld    r0, [STATE]           ; R3: R1 and the OCR. Its bits 31 and 30 are 0 until the card is ready (5.1)
        jal   r5, xchg
        ldi   r0, 0
        ld    r4, [STATE]
        cmpi  r4, 0
        bnz   not_up
        ld    r0, [OCR]
not_up: jal   r5, xchg
        ld    r0, [OCR+1]
        jal   r5, xchg
        ld    r0, [OCR+2]
        jal   r5, xchg
        ld    r0, [OCR+3]
        jmp   r1_send

; r4 = address of the block of the argument. Leaves if the card is not ready or has no such block.
block:  ld    r0, [STATE]
        cmpi  r0, 0
        bnz   illegal
        cmpi  r3, 0
        bnz   param
        ld    r3, [A3]
        ld    r4, [NBLOCKS]
        cmp   r3, r4
        bnn   param                 ; not below the number of blocks
        ldi   r4, TABLE
        own   r4, r4
        add   r4, r3
        st    r4, [BLOCK]
        ld    r4, [r4]
        jr    r6

cmd17:  jal   r6, block
        ldi   r0, 0
        jal   r5, xchg              ; R1
        ldi   r0, 0xFF
        jal   r5, xchg
        ldi   r0, 0xFE              ; start token
        jal   r5, xchg
        ldi   r3, 1
        ldih  r3, 1                 ; 257 words: the data and its CRC
rloop:  ld    r0, [r4]
        swap  r0, r0
        andi  r0, 0xFF
        jal   r5, xchg
        ld    r0, [r4]
        andi  r0, 0xFF
        jal   r5, xchg
        addi  r4, 1
        djnz  r3, rloop
        ld    r3, [READS]
        addi  r3, 1
        st    r3, [READS]
        jmp   idle

cmd24:  jal   r6, block
        ldi   r0, 0
        jal   r5, xchg              ; R1
        ldi   r0, 0xFF
token:  jal   r5, xchg
        cmpi  r1, 0xFE
        bnz   token
        ld    r4, [SCRATCH]
        ldi   r2, 0
        ldi   r3, 0
        ldih  r3, 1                 ; 256 words
wloop:  jal   r5, xchg              ; high byte
        jal   r6, crc
        swap  r0, r1                ; r1 has its high byte 0
        st    r0, [r4]
        ldi   r0, 0xFF
        jal   r5, xchg              ; low byte
        jal   r6, crc
        ld    r0, [r4]
        or    r0, r1
        st    r0, [r4]
        addi  r4, 1
        ldi   r0, 0xFF
        djnz  r3, wloop
        jal   r5, xchg              ; CRC, high byte
        st    r1, [HI]
        ldi   r0, BYTE4             ; the data response comes right after the CRC: its upper half is 0xE either way,
        st    r0, LU.TXC            ; and the lower half can wait until the CRC is checked
        ldi   r0, 0x0E
        jal   r5, xchg              ; CRC, low byte
        ld    r0, [HI]
        swap  r0, r0
        or    r0, r1
        cmp   r0, r2
        bz    good
        ld    r0, [CRC_ON]
        cmpi  r0, 0
        bz    good
        ldi   r0, 0x0B              ; 0xEB: rejected, CRC error
        st    r0, LU.TXD
        ldi   r0, BYTE8
        st    r0, LU.TXC
        waite LU.TXE
        st    r2, [r4]              ; not used again
        ld    r3, [CRC_BAD]
        addi  r3, 1
        st    r3, [CRC_BAD]
        jmp   idle
good:   ldi   r0, 0x05              ; 0xE5: accepted
        st    r0, LU.TXD
        st    r2, [r4]              ; its own CRC, after the 256 words: the host may have sent anything
        ld    r4, [BLOCK]           ; the new block takes the place of the old one, and nothing here looks at the select
        ld    r0, [r4]
        ld    r3, [SCRATCH]
        st    r3, [r4]
        st    r0, [SCRATCH]
        ld    r3, [WRITES]
        addi  r3, 1
        st    r3, [WRITES]
        ldi   r0, BYTE8
        st    r0, LU.TXC
        waite LU.TXE
        ldi   r0, 0                 ; busy, two bytes
        jal   r5, xchg
        jal   r5, xchg
        jmp   idle

; Queues r0, sleeps until the byte on the wire has ended and returns the one that came with it in r1.
xchg:   st    r0, LU.TXD
        waite LU.TXE | LU.EV0, get
        tsti  r7, EV_SEL
        bnz   gone
        ld    r1, LU.RXD
        jr    r5

; r2 = CRC16 (x^16 + x^12 + x^5 + 1) of r2 and the byte r1. Uses r0 and r7.
crc:    swap  r0, r2
        xor   r0, r1
        andi  r0, 0xFF              ; x
        ror4  r7, r0
        andi  r7, 0x0F
        xor   r0, r7                ; x ^= x >> 4
        andi  r2, 0xFF
        swap  r2, r2                ; crc << 8
        xor   r2, r0
        ror4  r7, r0                ; bits 15:12 = x[3:0], bits 3:0 = x[7:4]
        swap  r0, r7
        shl   r0, r0
        xor   r2, r0                ; x << 5
        mov   r0, r7
        andi  r0, 0x0F
        xor   r0, r7
        xor   r2, r0                ; x << 12
        jr    r6
