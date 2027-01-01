; SD card, CMD line (thread 0, line unit 0): reads every command, answers it as a table says and keeps the state of the card.
; Data page:
;   [0] state (0 idle, 1 ready, 2 ident, 3 stand-by, 4 transfer, 5 sending, 6 receiving)   [1] RCA in use   [2] 64 after CMD55
;   [3] errors for the next R1 (its high word)   [4] number of the last command with data
;   [8] how many good commands, which are in a ring of 32 x 4 words at 0x300
;   [9] RCA for CMD3   [10] [11] OCR   [12] how many bad commands
;   [64] + index: commands, [128] + index: after CMD55   [192] CID and [201] CSD as they travel
; Entry of the table: 2:0 answer (0 none, 1 R1, 2 CID, 3 CSD, 4 R3, 5 R6, 6 R7), 3 the RCA has to be mine,
;   6:4 next state (7 stays), 7 with data, 15:8 the states where it is legal, 0 = illegal

.equ STATE, 0
.equ RCA, 1
.equ APP, 2
.equ ERRORS, 3
.equ ASKED, 4
.equ SEEN, 8
.equ NEW_RCA, 9
.equ OCRH, 10
.equ OCRL, 11
.equ BAD, 12
.equ NOW_H, 13             ; argument of this command
.equ NOW_L, 14
.equ ENTRY, 15
.equ NUMBER, 16
.equ RING, 0x300
.equ DAT_PAGE, 0x200       ; of thread 2. Its word 1 ends a block

.equ CTRL_OFF, 0x008D      ; FABEN HUNT MSB TXEN: the receiver forgets what it had
.equ CTRL_15, 0x0E87       ; FABEN MSB RXEN TXEN, words of 15 bits
.equ CTRL_16, 0x0F87
.equ FREE5, 0x24           ; five bits with the line free
.equ OUT16, 0x1F           ; on the wire, and for the CRC
.equ OUT8, 0x17
.equ OUTCRC, 0x136         ; the 7 bits of the CRC
.equ RAW16, 0x3F           ; on the wire, not for the CRC
.equ RAW8, 0x37
.equ RAW7, 0x36
.equ RAW1, 0x30

start:  ldi   r0, 0
        st    r0, [STATE]
        st    r0, [RCA]
        st    r0, [APP]
        st    r0, [ERRORS]

next:   ld    r0, LU.STAT  ; our end bit has to be out
        tsti  r0, 1
        bnz   next
        ldi   r0, CTRL_OFF
        st    r0, LU.CTRL
        st    r0, LU.CRCL
        ld    r0, LU.RXD
        teste LU.RXF | LU.EV0 | LU.TXE
        li    r0, CTRL_15
        st    r0, LU.CTRL
        waite LU.EV0
first:  ld    r0, LU.STAT  ; a word keeps the size that CTRL had at its first bit
        swap  r0, r0
        tsti  r0, 15
        bz    first
        li    r0, CTRL_16
        st    r0, LU.CTRL
        waite LU.RXF
        ld    r2, LU.RXD   ; transmission bit, index, argument 31:24
        waite LU.RXF
        ld    r3, LU.RXD   ; argument 23:8
        ldi   r1, FREE5    ; five free clocks (NID), if this comes before the next falling edge
        st    r1, LU.TXC
        waite LU.RXF
        st    r1, LU.TXD   ; from here on the CRC stands still
        ld    r4, LU.RXD   ; argument 7:0, CRC, end bit
        ld    r6, LU.CRCH
        st    r1, LU.CRCL
        swap  r0, r2
        tsti  r0, 0x40
        bz    next         ; not from a host
        li    r1, 0x1200   ; what the end bit leaves of a good CRC
        cmp   r6, r1
        bnz   badcrc

; the argument, and the ring for the computer
        mov   r1, r2
        call  join         ; r6 = low byte of r1, high byte of r3
        st    r6, [NOW_H]
        mov   r1, r3
        mov   r3, r4
        call  join
        st    r6, [NOW_L]
        swap  r0, r2
        andi  r0, 0x3F
        st    r0, [NUMBER]
        ld    r1, [SEEN]
        mov   r3, r1
        andi  r3, 31
        add   r3, r3
        add   r3, r3
        li    r4, RING
        add   r3, r4
        st    r0, [r3]
        ld    r4, [NOW_H]
        st    r4, [r3+1]
        st    r6, [r3+2]
        addi  r1, 1
        st    r1, [SEEN]

; the table
        ld    r1, [APP]
        ldi   r4, 0
        st    r4, [APP]
        add   r1, r0
        addi  r1, 64
        own   r1, r1
        ld    r4, [r1]
        st    r4, [ENTRY]
        tsti  r4, 8
        bz    legal
        ld    r1, [NOW_H]
        ld    r3, [RCA]
        cmp   r1, r3
        bz    legal
        cmpi  r0, 7        ; for another card: silence, and CMD7 takes us out of the transfer state
        bnz   next
        ld    r1, [STATE]
        cmpi  r1, 4
        bnz   next
        ldi   r1, 3
        st    r1, [STATE]
        jmp   next
legal:  swap  r4, r4
        ld    r1, [STATE]
        addi  r1, 1
        jmp   shift
again:  shr   r4, r4
shift:  djnz  r1, again
        tsti  r4, 1
        bnz   good
        ld    r1, [ERRORS]
        ldi   r0, 0x40     ; ILLEGAL_COMMAND
        or    r1, r0
        st    r1, [ERRORS]
        jmp   next
badcrc: ld    r1, [BAD]
        addi  r1, 1
        st    r1, [BAD]
        ld    r1, [ERRORS]
        ldi   r0, 0x80     ; COM_CRC_ERROR
        or    r1, r0
        st    r1, [ERRORS]
        jmp   next

; r2, r3: the 32 bits of the answer. First the card status, which R1 and R6 need, with the state of before
good:   teste LU.TXE       ; of the free clocks
        ld    r3, [STATE]
        add   r3, r3
        addi  r3, 1        ; READY_FOR_DATA
        swap  r3, r3
        ld    r2, [ERRORS]
        cmpi  r0, 55
        bnz   plain
        ldi   r1, 64
        st    r1, [APP]
        addi  r3, 32       ; APP_CMD
plain:  ld    r4, [ENTRY]
        ror4  r1, r4
        andi  r1, 7
        cmpi  r1, 7
        bz    stays
        st    r1, [STATE]
stays:  tsti  r4, 0x80
        bz    nodata
        ld    r6, [SEEN]   ; the computer has to give the data, or take it
        st    r6, [ASKED]
        notify 1
        cmpi  r1, 6
        bnz   nodata
        signal FAR0        ; the receiver of the block has to be ready two clocks after this answer
nodata: andi  r4, 7
        bz    reset        ; CMD0
        cmpi  r4, 6
        bz    volts
        cmpi  r4, 5
        bz    newrca
        cmpi  r4, 4
        bz    ocr
        cmpi  r4, 1
        bnz   long

        cmpi  r0, 16       ; R1. Only blocks of 512 bytes
        bnz   width
        ld    r1, [NOW_L]
        li    r4, 512
        cmp   r1, r4
        bz    clear
        li    r4, 0x2000   ; BLOCK_LEN_ERROR
        or    r2, r4
        jmp   clear
width:  cmpi  r0, 6        ; ACMD6: only one line
        bnz   clear
        ld    r1, [NOW_L]
        cmpi  r1, 0
        bz    clear
        li    r4, 0x8000   ; OUT_OF_RANGE
        or    r2, r4
        jmp   clear
newrca: swap  r2, r2       ; R6: bits 23 and 22 of the status go to 15 and 14
        or    r3, r2
        ld    r2, [NEW_RCA]
        st    r2, [RCA]
clear:  ldi   r1, 0
        st    r1, [ERRORS]
        jmp   short

reset:  li    r1, DAT_PAGE
        st    r1, [r1+1]   ; a block that is on its way ends
        jmp   start

volts:  ld    r3, [NOW_L]  ; R7: the same back, if the voltage is 2.7 to 3.6 V
        swap  r1, r3
        andi  r1, 15
        cmpi  r1, 1
        bnz   next
        ldi   r2, 0
        swap  r1, r1
        andi  r3, 255
        or    r3, r1
        jmp   short

ocr:    ld    r2, [OCRH]
        ld    r3, [OCRL]
        ldi   r0, 0x3F
        ld    r1, [NOW_H]
        not   r4, r1
        and   r4, r2
        shl   r4, r4       ; bit 15: we are a big card and the host does not know them
        bn    notyet
        andi  r1, 255
        ld    r4, [NOW_L]
        or    r1, r4
        bz    short        ; only a question
        or    r2, r2       ; bit 15 of OCRH: ready
        bnn   short
        ldi   r1, 1
        st    r1, [STATE]
        jmp   short
notyet: shl   r2, r2
        shr   r2, r2

; six bytes: index, r2, r3, CRC. An index of 63 is R3, without a CRC
short:  swap  r4, r2
        andi  r4, 255
        swap  r6, r0
        or    r6, r4
        ldi   r1, OUT16
        call  tx
        mov   r1, r2
        call  join
        ldi   r1, OUT16
        call  tx
        mov   r6, r3
        ldi   r1, OUT8
        call  tx
        li    r1, OUTCRC
        cmpi  r0, 0x3F
        bnz   sum
        ldi   r1, RAW7
sum:    ldi   r6, 127
        call  tx
        ldi   r1, RAW1
        call  tx
        jmp   next

; 17 bytes of the table: CID or CSD
long:   ldi   r3, 192
        cmpi  r4, 2
        bz    cid
        ldi   r3, 201
cid:    own   r3, r3
        ldi   r2, 8
words:  ld    r6, [r3]
        addi  r3, 1
        ldi   r1, RAW16
        call  tx
        djnz  r2, words
        ld    r6, [r3]
        ldi   r1, RAW8
        call  tx
        jmp   next

tx:     st    r1, LU.TXC
        st    r6, LU.TXD
        waite LU.TXE
        ret

; r6 = low byte of r1, high byte of r3
join:   mov   r6, r1
        andi  r6, 255
        swap  r6, r6
        swap  r1, r3
        andi  r1, 255
        or    r6, r1
        ret
