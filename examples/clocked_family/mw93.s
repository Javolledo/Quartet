; An EEPROM 93C46 of 64 words of 16 bits. Line unit: microwire.v, which finds the start bit, shifts and shows the
; status. This thread decodes the eight bits after the start bit and keeps the words in words 128 to 191 of its page,
; so that the byte 10aaaaaa of a READ is the address in the page as it is.
;
; READ: the first word is queued 9 instructions after the address is there, and the clock of the controller has one
; period for that: 1 MHz at most. ERASE and WRITE take TW units of 16384 clocks, and DO says when it is over.
.equ EWEN, 0            ; 1 after EWEN
.equ TW, 1
.equ CYCLES, 2          ; programming cycles since the load
.equ CTRL_IDLE, 3       ; CTRL of the line unit without TXEN
.equ CTRL_ON, 4
.equ BUSY, 0x1F         ; TXC while nothing is queued: show the status, low
.equ READY, 0x3F        ; show it high
.equ TXC_DATA, 0x0F     ; 16 bits, no status

        ldi   r6, TXC_DATA
        ld    r4, LU.RXD                ; a word that nobody has read
next:   waite LU.RXF                    ; two bits of opcode and six of address
        ld    r0, LU.RXD
        tsti  r0, 0x80
        bz    low
        tsti  r0, 0x40
        bnz   erase

        st    r6, LU.TXC                ; READ, 10aaaaaa
        own   r1, r0
        ld    r2, [r1]
        st    r2, LU.TXD
        teste LU.EV0
stream: addi  r0, 1                     ; sequential read: the word after the last is the first
        andi  r0, 0xBF
        own   r1, r0
        ld    r2, [r1]
        waite LU.TXE | LU.EV0, get
        tsti  r7, 4
        bnz   ended
        st    r2, LU.TXD
        jmp   stream

erase:  teste LU.EV0                    ; 11aaaaaa
        andi  r0, 0xBF
        own   r1, r0
        li    r2, 0xFFFF
        waite LU.EV0                    ; the cycle starts when CS falls
        ld    r3, [EWEN]
        cmpi  r3, 0
        bz    next
        st    r2, [r1]
        jmp   program

low:    teste LU.EV0
        tsti  r0, 0x40
        bnz   write
        tsti  r0, 0x20
        bnz   high
        tsti  r0, 0x10
        bnz   wral
        ldi   r1, 0                     ; 00 00xxxx EWDS
        st    r1, [EWEN]
        jmp   ended
high:   tsti  r0, 0x10                  ; 00 11xxxx EWEN, 00 10xxxx ERAL
        bz    eral
        ldi   r1, 1
        st    r1, [EWEN]
ended:  ld    r0, [CTRL_IDLE]           ; drop a word that was queued as CS fell
        st    r0, LU.CTRL
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        ld    r0, LU.RXD                ; the bytes that came in during a READ
        teste LU.TXE | LU.RXF | LU.EV0
        jmp   next

write:  addi  r0, 64                    ; 01aaaaaa -> 10aaaaaa
        own   r1, r0
        call  word
        waite LU.EV0
        ld    r3, [EWEN]
        cmpi  r3, 0
        bz    next
        st    r2, [r1]
        jmp   program

wral:   call  word
        jmp   fill
eral:   li    r2, 0xFFFF
fill:   waite LU.EV0
        ld    r3, [EWEN]
        cmpi  r3, 0
        bz    next
        li    r1, BUSY                  ; before the loop, which takes 17 us
        st    r1, LU.TXC
        ldi   r0, 128
each:   own   r1, r0
        st    r2, [r1]
        addi  r0, 1
        cmpi  r0, 192
        bnz   each

program:
        li    r1, BUSY
        st    r1, LU.TXC
        ld    r2, [TW]
        li    r3, 16384
        sync  r3
cycle:  waitt r3
        djnz  r2, cycle
        ld    r2, [CYCLES]
        addi  r2, 1
        st    r2, [CYCLES]
        teste LU.TXE | LU.EV0           ; the ends of the status checks
        ld    r0, LU.RXD
        teste LU.RXF
        li    r1, READY
        st    r1, LU.TXC
        jmp   next

; The 16 bits of WRITE and WRAL, as two bytes, into r2. A CS that falls first ends the command.
word:   waite LU.RXF | LU.EV0, get
        tsti  r7, 4
        bnz   ended
        ld    r2, LU.RXD
        swap  r2, r2
        waite LU.RXF | LU.EV0, get
        tsti  r7, 4
        bnz   ended
        ld    r3, LU.RXD
        or    r2, r3
        ret
