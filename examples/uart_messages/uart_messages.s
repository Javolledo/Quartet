; UART messages: cuts the received bytes into messages by rules that are in data memory, and sends messages.
; The line unit runs uart.v of ../uart. One thread: it sleeps until a byte, a free transmit buffer or the deadline.
;
; Rules are in two banks of 64 words, r5 points to the one in use. The host writes the other one and then WANT: the
; thread takes it between two messages.
;
; Silence: every byte sets the deadline. When it ends and no later byte has started, the message ends, or the start
; bytes found so far are forgotten. A deadline reaches 32767 clocks, so the silence is FIRST clocks and then TICKS
; more ticks. A look that is due while a byte is still being worked on comes late: see QUIET_MIN in the host code.
; A shorter silence only marks the message. When the ticks left come to that point and a message is open, the thread
; writes the word B_ODD with one more bit. The parity of each byte is xor'ed with that word, so a byte that comes
; after it carries PAUSED at no cost for the bytes. The end of a message puts the word back.

; words of the page
.equ WANT, 0            ; host: bank to use
.equ USED, 1            ; thread: bank in use
.equ SWITCHED, 2        ; thread: MSG_HEAD when it took that bank
.equ MSG_HEAD, 3        ; thread: messages given to the host
.equ MSG_TAIL, 4        ; host: messages taken
.equ DATA_TAIL, 5       ; host: words taken from the ring
.equ TX_PTR, 6          ; host, then thread: next word to send
.equ TX_N, 7            ; host, written last: words to send. Thread: 0 when all are in the line unit
.equ DROPPED, 8         ; thread: bytes thrown away before a start
.equ MISSED, 9          ; thread: messages with no room at all
.equ DATA_HEAD, 10      ; thread: words of complete messages put in the ring
.equ TARGET, 11         ; length of the open message, 0 if not known
.equ ROOM, 12           ; free words of the ring; below 0: minus the bytes that were not stored
.equ PREV, 13           ; byte before this one
.equ ERRS, 14           ; flags of the open message
.equ LEFT, 15           ; ticks left of the silence
.equ HISTORY, 16        ; flags of the last four bytes while a start is looked for, the newest in bits 5:4
.equ NOW_ERR, 17        ; flags of this byte
.equ RBASE, 18          ; set by add(): the ring, and the bit of this line unit in ERR2
.equ REND, 19
.equ RSIZE, 20
.equ UNITBIT, 21
.equ TICK, 22
.equ QUEUE, 64          ; 32 messages: words stored, flags
.equ QUEUE_SIZE, 32

; words of a bank
.equ B_STOP, 0          ; the stop bit in a received word
.equ B_DATA, 1          ; the data bits
.equ B_PAR, 2           ; data and parity bits, 0 without parity
.equ B_ODD, 3           ; 1 with odd parity. The thread writes it: see B_ODD_PAUSED
.equ B_NSTART, 4        ; start bytes
.equ B_SBIT, 5          ; bit of the match state that says they are all there
.equ B_SERR, 6          ; part of HISTORY that belongs to them
.equ B_EBIT, 7          ; as B_SBIT, for the end bytes
.equ B_FIXED, 8         ; fixed length, or 0
.equ B_FEND, 9          ; length at which the length field is complete, or 0
.equ B_HMASK, 10        ; 0xFF if the field has two bytes
.equ B_LITTLE, 11       ; its low byte comes first
.equ B_VMIN, 12         ; lowest and highest value of the field that give a length that can be
.equ B_VMAX, 13
.equ B_ADD, 14          ; length = field + B_ADD
.equ B_MAX, 15
.equ B_FIRST, 16        ; clocks of the first part of the silence, 0 without timeout
.equ B_TICKS, 17
.equ B_BUSY, 18         ; STAT bits that say that a byte is coming; without timeout, bits that are never all 0
.equ B_PAUSE, 19        ; ticks left at which a silence marks the open message, 0: never
.equ B_ODD_PAUSED, 20   ; B_ODD and bit 10, which comes out of the parity as PAUSED
.equ B_ODD_PLAIN, 21    ; B_ODD as the host wrote it
.equ B_LOW, 24          ; 16 words by low nibble of a byte: bit i start byte i fits, bit 4+i end byte i fits
.equ B_HIGH, 40         ; the same by high nibble

; flags of a message: why it ended in bits 2:0, then its errors
.equ BY_END, 1
.equ BY_LENGTH, 2
.equ BY_TIMEOUT, 3
.equ BY_MAXIMUM, 4
.equ NOT_STORED, 0x08   ; only inside the thread: the queue was full
.equ PARITY, 0x10
.equ FRAMING, 0x20
.equ LOST, 0x40
.equ BAD_LENGTH, 0x80
; PAUSED, 0x4000: a silence over `pause` before one of its bytes. The bit leaves HISTORY before it can be taken for
; an error of another byte.

; r0 match state of the start or end bytes, r1 byte, r4 write pointer of the ring, r5 bank, r6 length of the open
; message (0 none), r7 flags found by waite, and return address

        ld r4, [RBASE]
        ldi r6, 0
        ldi r5, 0               ; not a bank address: `between` loads [WANT] into r5, [USED] and clears r0
        ld r1, LU.RXD           ; drop any unread byte and clear LU.RXF
        sync r6                 ; due at once: the ticks start
        jmp between

loop:   waite LU.RXF | LU.TXE, to, get
        tsti r7, 0x22           ; RXF, of this unit or of the other one
        bz quiet

; ---- a byte
        ld r2, [r5+B_FIRST]
        sync r2                 ; the silence starts here
        ld r2, [r5+B_TICKS]
        st r2, [LEFT]
        ld r1, LU.RXD
        ld r2, [r5+B_PAR]
        and r2, r1
        par r2, r2
        ld r3, [r5+B_ODD]
        xor r2, r3              ; 1: wrong parity
        ror4 r2, r2
        swap r2, r2             ; 1 is now PARITY, and bit 10 is PAUSED
        ld r3, [r5+B_STOP]
        and r3, r1
        bnz stopped
        addi r2, FRAMING
stopped:
        st r2, [NOW_ERR]
        ld r3, [r5+B_DATA]
        and r1, r3
        cmpi r6, 0
        bnz inside
        ld r3, [r5+B_SBIT]
        cmpi r3, 0
        bnz hunt
        jal r7, open            ; no start bytes: this byte opens a message

; ---- a byte of the open message
inside: addi r6, 1
        ld r3, [NOW_ERR]
        ld r2, [ERRS]
        or r2, r3
        st r2, [ERRS]
        ld r3, [ROOM]
        addi r3, -1
        st r3, [ROOM]
        bn stored               ; no room: it counts for the rules, and is not kept
        st r1, [r4]
        addi r4, 1
        ld r3, [REND]
        cmp r4, r3
        bnz stored
        ld r4, [RBASE]
stored: ld r3, [r5+B_EBIT]
        cmpi r3, 0
        bz no_end
        jal r7, match
        ror4 r3, r3             ; the end bytes are in bits 7:4
        add r0, r0
        addi r0, 1
        and r0, r3
        ld r3, [r5+B_EBIT]
        and r3, r0
        bz no_end
        ldi r3, BY_END
        jmp finish
no_end: ld r3, [r5+B_FEND]
        cmp r6, r3
        bnz length
; the length field is complete
        ld r3, [PREV]
        ld r2, [r5+B_HMASK]
        and r3, r2
        swap r3, r3
        or r3, r1
        ld r2, [r5+B_LITTLE]
        cmpi r2, 0
        bz value
        swap r3, r3
value:  ld r2, [r5+B_VMIN]
        cmp r3, r2
        bn bad_len
        ld r2, [r5+B_VMAX]
        cmp r2, r3
        bn bad_len
        ld r2, [r5+B_ADD]
        add r3, r2
        st r3, [TARGET]
length: ld r3, [TARGET]
        cmp r6, r3
        bnz no_len
        ldi r3, BY_LENGTH
        jmp finish
no_len: ld r3, [r5+B_MAX]
        cmp r6, r3
        bnz grows
        ldi r3, BY_MAXIMUM
        jmp finish
grows:  st r1, [PREV]
        jmp after
bad_len:
        ld r2, [ERRS]
        ldi r3, BAD_LENGTH
        or r2, r3
        st r2, [ERRS]
        jmp length              ; TARGET stays 0: another rule ends it

; ---- looking for the start bytes
hunt:   ld r3, [HISTORY]
        add r3, r3
        add r3, r3
        or r3, r2
        st r3, [HISTORY]
        jal r7, match
        add r0, r0
        addi r0, 1
        and r0, r3
        ld r3, [DROPPED]
        addi r3, 1
        st r3, [DROPPED]
        ld r2, [r5+B_SBIT]
        and r2, r0
        bz after
        ld r2, [r5+B_NSTART]    ; found: they were not thrown away
        sub r3, r2
        st r3, [DROPPED]
        jal r7, open
        ld r2, [HISTORY]        ; the errors of the start bytes: fold their pairs of bits into one
        ld r3, [r5+B_SERR]
        and r2, r3
        ror4 r3, r2
        or r2, r3
        shr r3, r2
        shr r3, r3
        or r2, r3
        andi r2, PARITY | FRAMING
        ld r3, [ERRS]
        or r3, r2
        st r3, [ERRS]
        jmp after

; r3 = the positions of the start and end bytes where r1 fits
match:  mov r3, r1
        andi r3, 15
        add r3, r5
        ld r3, [r3+B_LOW]
        ror4 r2, r1
        andi r2, 15
        add r2, r5
        ld r2, [r2+B_HIGH]
        and r3, r2
        jr r7

; ---- opens a message
open:   ld r3, [MSG_HEAD]
        ld r2, [MSG_TAIL]
        sub r3, r2
        cmpi r3, QUEUE_SIZE
        bn queued
        ldi r2, NOT_STORED
        ldi r3, 0
        jmp opened
queued: ld r3, [DATA_TAIL]
        ld r2, [DATA_HEAD]
        sub r3, r2
        ld r2, [RSIZE]
        add r3, r2
        ldi r2, 0
opened: st r3, [ROOM]
        st r2, [ERRS]
        ld r3, [r5+B_FIXED]
        st r3, [TARGET]
        ld r6, [r5+B_NSTART]
        ldi r0, 0
        jr r7

; ---- the silence of the limit has passed
silent: mov r3, r6
        or r3, r0
        bz tick                 ; no message open and no start on its way
        ld r3, LU.STAT
        ld r2, [r5+B_BUSY]
        and r3, r2
        bnz tick                ; a byte started in time
        ldi r0, 0               ; the silence breaks a start, too
        cmpi r6, 0
        bz tick
        ldi r3, BY_TIMEOUT      ; and on into finish

; ---- the message ends, r3 says why
finish: ld r2, [ERRS]
        or r2, r3
        ld r3, SYS.ERR2         ; the host clears it when it has read a message that says LOST
        ld r7, [UNITBIT]
        and r3, r7
        bz no_overrun
        ldi r3, LOST
        or r2, r3
no_overrun:
        tsti r2, NOT_STORED
        bnz missed
        ld r3, [ROOM]
        addi r3, 0
        bnn whole
        ldi r7, LOST
        or r2, r7
        add r3, r6              ; the length without the bytes that did not fit
        jmp sized
whole:  mov r3, r6
sized:  ld r7, [r5+B_NSTART]    ; the start bytes are not in the ring
        sub r3, r7
        ld r7, [DATA_HEAD]
        add r7, r3
        st r7, [DATA_HEAD]
        ld r1, [MSG_HEAD]
        add r1, r1
        andi r1, 2*QUEUE_SIZE-1
        addi r1, QUEUE
        own r1, r1
        st r3, [r1]
        st r2, [r1+1]
        ld r3, [MSG_HEAD]
        addi r3, 1
        st r3, [MSG_HEAD]
        jmp closed
missed: ld r3, [MISSED]
        addi r3, 1
        st r3, [MISSED]
closed: notify 1
        ld r2, [r5+B_ODD_PLAIN]
        st r2, [r5+B_ODD]       ; no pause in the next one
        ldi r6, 0
        ldi r0, 0
        jmp between             ; no message is open

; ---- no byte: the deadline, or only the transmit buffer
quiet:  bndue after
        ld r2, [LEFT]
        addi r2, -1
        bz silent               ; and LEFT stays 1
        st r2, [LEFT]
        ld r3, [r5+B_PAUSE]
        cmp r2, r3
        bnz tick
        cmpi r6, 0
        bz tick
        ld r2, [r5+B_ODD_PAUSED]
        st r2, [r5+B_ODD]
tick:   ld r2, [TICK]
        waitt r2                ; it is due: this only moves the deadline on

; ---- between bytes: a change of rules, then the transmitter
after:  cmpi r6, 0
        bnz transmit
between:
        ld r2, [WANT]
        cmp r2, r5
        bz transmit
        mov r5, r2
        ld r2, [MSG_HEAD]
        st r2, [SWITCHED]
        st r5, [USED]           ; last: the host reads SWITCHED as soon as it sees this
        ldi r0, 0
transmit:
        ld r2, [TX_N]
        cmpi r2, 0
        bz loop
        ld r3, LU.STAT
        tsti r3, 2              ; the transmit buffer is full
        bnz loop
        ld r3, [TX_PTR]
        ld r2, [r3]
        st r2, LU.TXD
        addi r3, 1
        st r3, [TX_PTR]
        ld r2, [TX_N]
        addi r2, -1
        st r2, [TX_N]
        jmp loop
