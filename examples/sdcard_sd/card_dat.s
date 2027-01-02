; SD card, DAT0 (thread 2, line unit 1): sends a block when the computer asks for it, receives one after CMD24.
; Data page:
;   [0] job: 1 = send. The thread writes 0 at the end   [1] not 0 = end what you do (CMD0)
;   [2] words to send, without the CRC   [3] how many blocks were received   [4] how many with a wrong CRC
;   [5] 1 = the card is busy until the computer raises MAIL1
; The block is at 0x100. The state of the card is word 0 of the page of thread 0.

.pin  CLK, uio5
.equ JOB, 0
.equ CANCEL, 1
.equ WORDS, 2
.equ BLOCKS, 3
.equ WRONG, 4
.equ BUSY, 5
.equ BLOCK, 0x100
.equ CTRL_OFF, 0x008D      ; FABEN HUNT MSB TXEN
.equ CTRL_16, 0x0F87       ; FABEN MSB RXEN TXEN, words of 16 bits
.equ OUT16, 0x1F           ; on the wire, and for the CRC
.equ OUTCRC, 0x13F
.equ RAW1, 0x30            ; on the wire, not for the CRC
.equ RAW4, 0x33
.equ RAW5, 0x34
.equ RAW16, 0x3F
.equ STEP, 1000            ; clocks between two looks at CANCEL

start:  ldi   r0, 0
        st    r0, [JOB]
        st    r0, [BUSY]
        teste MAIL0                 ; drop any old CMD24/read wake-up from before a stop
next:   ldi   r0, CTRL_OFF
        st    r0, LU.CTRL
        waite MAIL0
        ldi   r0, 0
        st    r0, [CANCEL]
        ld    r0, [JOB]
        cmpi  r0, 1
        bz    send

; ---- receive: armed before the answer to CMD24 has ended
        ld    r0, LU.RXD
        st    r0, LU.CRCL
        teste LU.RXF | LU.EV0 | LU.EV1 | LU.TXE
        li    r0, CTRL_16
        st    r0, LU.CTRL
        li    r4, STEP
idle:   sync  r4
        waite LU.EV0, to
        bnz   begins
        ld    r0, [CANCEL]
        cmpi  r0, 0
        bz    idle
        jmp   next
begins: li    r1, BLOCK
        li    r2, 256
        ldi   r3, CTRL_OFF
word:   waite LU.RXF
        ld    r0, LU.RXD
        st    r0, [r1]
        addi  r1, 1
        djnz  r2, word
        ldi   r0, RAW5
        st    r0, LU.TXC
        teste LU.TXE
        ldi   r6, 0b01011  ; start, 101 = wrong, end
        li    r1, 0x1021   ; what the end bit leaves of a good CRC
        waite LU.RXF       ; the CRC of the block
        teste LU.EV1
        waite LU.EV1       ; the end bit
        st    r3, LU.CTRL  ; the receiver stops, and with it the CRC
        ld    r0, LU.CRCH
        cmp   r0, r1
        bnz   bad
        ldi   r6, 0b00101  ; 010 = accepted
bad:    waite LU.EV1       ; first free clock
        waitp CLK, 0       ; the next falling edge but one starts the status: two free clocks
        st    r6, LU.TXD
        waite LU.TXE
        cmpi  r6, 0b00101
        bz    accept
        ld    r0, [WRONG]
        addi  r0, 1
        st    r0, [WRONG]
        call  transfer
        notify 2
        jmp   next
accept: ldi   r0, 1
        st    r0, [BUSY]
        ld    r0, [BLOCKS]
        addi  r0, 1
        st    r0, [BLOCKS]
        teste MAIL1
        notify 2
        ldi   r6, 0
        ldi   r1, RAW4
busy:   call  tx           ; low
        teste MAIL1
        bz    busy
        call  transfer     ; before the line says that we are ready
        ldi   r0, 0
        st    r0, [BUSY]
        ldi   r6, 1
        ldi   r1, RAW1
        call  tx
out:    ld    r0, LU.STAT
        tsti  r0, 1
        bnz   out
        jmp   next

; ---- send
send:   ldi   r4, 0
        ld    r4, [r4]
        cmpi  r4, 5
        bnz   cut          ; CMD0 came while the computer looked for the block
        st    r0, LU.CRCL
        teste LU.TXE
        ldi   r6, 0b1110   ; the start bit, with three ones before it: the next word needs more than one bit of time
        ldi   r1, RAW4
        call  tx
        li    r3, BLOCK
        ld    r2, [WORDS]
        ldi   r1, OUT16
data:   ld    r6, [r3]
        addi  r3, 1
        call  tx
        ld    r0, [CANCEL]
        cmpi  r0, 0
        bnz   cut
        djnz  r2, data
        li    r1, OUTCRC
        call  tx
        ldi   r6, 1
        ldi   r1, RAW1
        call  tx
sent:   ld    r0, LU.STAT
        tsti  r0, 1
        bnz   sent
        call  transfer
cut:    ldi   r0, 0
        st    r0, [JOB]
        jmp   next

; back to the transfer state, unless CMD0 came
transfer:
        ldi   r4, 0
        ld    r0, [r4]
        cmpi  r0, 5
        bn    other
        ldi   r0, 4
        st    r0, [r4]
other:  ret

tx:     st    r1, LU.TXC
        st    r6, LU.TXD
        waite LU.TXE
        ret
