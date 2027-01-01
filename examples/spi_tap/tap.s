; Follows what the controller reads, and gives the line unit the bytes to change. Its partner runs trigger.s.
;
; The receiver gives a word every four bits, but the third one of a command has only three: A23 to A21. So from there on the words end at
; bit A1 of the address, and at D5 and D1 of every byte.
; This thread reads every word, also those of the data that it does not need. So a word that gets lost is an error in ERR2, and
; the host knows that the clock was too fast, or the select too short.
;
; While the command and the address arrive, a walk through a tree of tables, one step per word, takes r0 to the record of
; the line of 32 bytes that contains the address. It never compares and never branches, so it always takes the same time.
; Lines without changes have a record too, the empty one. So everything after the walk is one single case.
;
; Record of a line:   +0..15   one word per pair of bytes, bits interleaved, for the first byte of a read
;                     +16      its list of bytes
; List of bytes:      +0       the list of the next line
;                     +1..33   F and byte, for the 32 bytes and for the first one of the next line. Bit 15: tell the partner
; Root of a table:    +0..15   first step of the walk     +17  ring of runs
; Run:                +0 line before the run, low half   +1 list of the line after it   +2 high half   +3 next run of the ring

.pin CS, ui5

.equ ROOT, 0                ; written by the host: table for the next command
.equ BUSY, 1                ; table of the last command
.equ LOG, 2                 ; entry of the log to fill
.equ COUNT, 3               ; commands written in the log
.equ HIGH, 4                ; A23..A21 of the present line
.equ HIGH_MASK, 5           ; size of the flash
.equ FIRST, 6               ; for the partner: the words of the first two bytes of a read
.equ SECOND, 9
.equ OPCODE, 11             ; for the partner: opcode / 2 in the low byte
.equ FOUR_BITS, 13          ; LU.CTRL with this size of a word
.equ THREE_BITS, 14
.equ BEGUN, 15              ; mask for LU.STAT: a word has begun, or the select is high

.equ BYTES, 16
.equ RUNS, 17

.equ LOG_TIME, 0            ; entry of the log
.equ LOG_HEAD, 2
.equ LOG_LINE, 3
.equ LOG_OFFSET, 4
.equ LOG_END_LINE, 5
.equ LOG_END_LEFT, 6
.equ NO_CHANGE, 64
.equ LOG_KIND, 7            ; high half of the last line, or one of these two in the high byte
.equ NO_DATA, 0x80          ; low byte: words received, or r7 if A1 came
.equ FIRST_BYTE, 0x90       ; the command ended in the first byte. Low byte: r7
.equ LOG_NEXT, 8            ; address of the next entry: the host writes the ring
.equ LOG_A1, 10             ; time of A1. The partner writes it, and the ones of A7, A0 and D7. NOT_FOLLOWED: it gave a pulse
.equ LOG_LAST, 11           ; time of the last bit, if the command ended near A0

.equ NOT_FOLLOWED, 4
.equ EV_SELECT, 8           ; LU.EV1 in the mask of waite: the select rose
.equ RECEIVED, 2            ; LU.RXF
.equ OPCODE_FAST, 4         ; the bit of [OPCODE] that tells 0Bh from 03h
.equ TWO_BYTES, 0x1F        ; TXC: 16 bits, two bytes interleaved
.equ ONE_BYTE, 8            ; TXC: F and 8 bits
.equ A0, 8                  ; in the word that ends at D5

        teste LU.RXF | LU.EV0 | LU.EV1
        ld    r2, [LOG]
        jmp   idle

; The end of a command, in each place where it can come. From here to the next command every instruction counts: it adds to the
; time that the select has to stay high. So the host does the arithmetic. The longest way goes straight on.
short_0:
        ldi   r4, 0                 ; words received
        jmp   head
short_1:
        ldi   r4, 1
        jmp   head
short_2:
        ldi   r4, 2
        jmp   head
short_3:
        ldi   r4, 3
head:   ld    r6, LU.RXS
        st    r5, LU.CTRL           ; the next command begins with four bits, wherever this one ended
        jmp   short
short_a5:
        ldi   r4, 6
short:  st    r6, [r2+LOG_LINE]     ; the last 16 bits
        st    r7, [r2+LOG_OFFSET]   ; if one more word came together with the end, the host counts it
kind:   ldih  r4, NO_DATA
        st    r4, [r2+LOG_KIND]
        jmp   finish
cut:    tsti  r7, RECEIVED
        bnz   nodata
        ldi   r4, 7
        jmp   kind
nodata: ld    r3, LU.RXS            ; A15..A0
        st    r3, [r2+LOG_OFFSET]
        ld    r3, LU.CAP
        st    r3, [r2+LOG_LAST]
        ldih  r7, NO_DATA           ; its low byte is 8 or more, for EV_SELECT is in it
        st    r7, [r2+LOG_KIND]
        jmp   finish
half:   swap  r7, r7                ; the select rose after D5. The high byte tells it to the host, and if the word of D1 came too.
        or    r4, r7                ; With 32 words left, r6 is not yet the new line
        or    r0, r0
        bnz   done
        addi  r4, NO_CHANGE         ; or there is no new line
done:   ld    r2, [LOG]
        st    r6, [r2+LOG_END_LINE]
        st    r4, [r2+LOG_END_LEFT]
        jmp   finish
cut_first:
        add   r4, r0
        st    r4, [r2+LOG_OFFSET]
        ldih  r7, FIRST_BYTE        ; its flags tell if the byte did come
        st    r7, [r2+LOG_KIND]
finish: ld    r0, [COUNT]
        addi  r0, 1
        st    r0, [COUNT]
        ld    r2, [r2+LOG_NEXT]
        st    r2, [LOG]

idle:   waitp CS, 0
        now   r0
        nowh  r1
        st    r0, [r2+LOG_TIME]
        st    r1, [r2+LOG_TIME+1]
        ldi   r4, NOT_FOLLOWED
        st    r4, [r2+LOG_A1]
        ld    r6, [BEGUN]
        ld    r3, [THREE_BITS]
        ld    r5, [FOUR_BITS]
        waite LU.RXF | LU.EV1, get  ; the first half of the opcode
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short_0
; A word takes its size with its first bit. So the size of the third word goes to LU.CTRL when the second one has begun, and back when the
; third one has. That leaves the time of three bits or more. The first step of the walk is here too: no time for a loop until A17.
second: ld    r0, LU.STAT
        and   r0, r6
        bz    second
        st    r3, LU.CTRL
        ld    r0, [ROOT]
        st    r0, [BUSY]
        add   r1, r0
        ld    r0, [r1]
        waite LU.RXF | LU.EV1, get  ; the second half
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short_1
third:  ld    r7, LU.STAT
        and   r7, r6
        bz    third
        st    r5, LU.CTRL
        add   r1, r0
        ld    r0, [r1]
        waite LU.RXF | LU.EV1, get  ; A21
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short_2
        add   r1, r0
        ld    r0, [r1]
        waite LU.RXF | LU.EV1, get  ; A17
        ld    r6, LU.RXS
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short_3
        add   r1, r0
        ld    r0, [r1]
        st    r6, [r2+LOG_HEAD]     ; opcode, A23..A17
        swap  r1, r6
        st    r1, [OPCODE]
        ldi   r4, 4                 ; words received
        waite LU.RXF | LU.EV1, get  ; A13
        ld    r6, LU.RXS
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short
        add   r1, r0
        ld    r0, [r1]
        ldi   r4, 5
        waite LU.RXF | LU.EV1, get  ; the word ends at A9
        signal PAIR0                ; the partner counts bits from here,
        teste LU.EV0                ; and not this one
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short
        add   r1, r0
        ld    r0, [r1]
        ld    r7, [HIGH_MASK]
        swap  r5, r6                ; r6 ends at A13
        and   r5, r7
        st    r5, [HIGH]

        waite LU.RXF | LU.EV1, get  ; A5
        ld    r6, LU.RXS            ; the line: A20..A5. Read it at once: the next bit moves it
        ld    r1, LU.RXD
        tsti  r7, EV_SELECT
        bnz   short_a5
        st    r5, [r2+LOG_KIND]
        ldi   r3, TWO_BYTES
        st    r3, LU.TXC
        add   r1, r0
        ld    r0, [r1]              ; the record
        st    r6, [r2+LOG_LINE]
        ld    r3, [OPCODE]
        tsti  r3, OPCODE_FAST
        bnz   fast

; The race of this program: from A1 the first data bit is two clocks away.
        waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD            ; A4..A1
        add   r1, r0
        ld    r3, [r1]
        st    r3, LU.TXD            ; both candidates. The line unit picks one with A0
        tsti  r7, EV_SELECT
        bnz   cut
        mov   r4, r1
        sub   r4, r0
        shl   r4, r4                ; place of the byte in its line, still without A0
        ld    r1, [r0+BYTES]
first:  ld    r5, [r1]
        add   r1, r4
        ldi   r0, 0

        waite LU.RXF | LU.EV1, get  ; A0, D7, D6, D5
        ld    r3, LU.RXD
        tsti  r7, EV_SELECT
        bnz   nodata
        tsti  r3, A0
        bz    even
        ldi   r0, 1
even:   st    r0, LU.TXC            ; D0 did not fit in the word of two bytes. The odd lane loses one bit more when that word
        add   r1, r0                ; ends, so it needs D1 and D0: as many bits as A0 + 1
        ld    r3, [r1+1]
        st    r3, LU.TXD
        ldi   r7, ONE_BYTE
        st    r7, LU.TXC
        ld    r3, [r1+2]
        waite LU.RXF | LU.EV1, get  ; D1
        st    r3, [SECOND]          ; first this: the partner looks at it at once
        st    r3, LU.TXD
        ld    r3, LU.RXD
        tsti  r7, EV_SELECT
        bnz   cut_first
        ld    r3, [r1+1]
        st    r3, [FIRST]
        add   r4, r0
        st    r4, [r2+LOG_OFFSET]
        not   r0, r4                ; 0 only for the dummy byte before a whole line
        mov   r4, r0
        addi  r4, 33                ; words left in this record, with the one just sent. The last one is of the next line
        addi  r1, 2
        ld    r2, [BUSY]
        ld    r2, [r2+RUNS]

; One turn per byte. r1 word sent, r6 line, r4 words left, r5 continues here after the line, r2 run to look at.
; r0 = 0: the next time that 32 words are left is not a change of line.
loop:   waite LU.RXF | LU.EV1, get  ; D5
        ld    r3, LU.RXD
        tsti  r7, EV_SELECT
        bnz   done
        addi  r1, 1
        djnz  r4, same
        ldi   r4, 32
        mov   r1, r5
        addi  r1, 2                 ; its first byte was the last one of the list before
        ld    r5, [r5]
same:   ld    r3, [r1]
        or    r3, r3
        bn    tell
        waite LU.RXF | LU.EV1, get  ; D1
        st    r3, LU.TXD
sent:   ld    r3, LU.RXD
        tsti  r7, EV_SELECT
        bnz   half
        cmpi  r4, 32                ; the first byte after a change of line: here and not above, where there is no time for it
        bz    line
look:   ld    r3, [r2]              ; does a run start after this line? One look per byte: at most 30 runs
        cmp   r3, r6
        bz    maybe
        ld    r2, [r2+3]
        jmp   loop
maybe:  ld    r3, [HIGH]
        ld    r7, [r2+2]
        cmp   r3, r7
        bnz   other
        ld    r5, [r2+1]
other:  ld    r2, [r2+3]
        jmp   loop

tell:   waite LU.RXF | LU.EV1, get
        signal PAIR1                ; the next byte is the one of the trigger
        teste LU.EV0
        st    r3, LU.TXD
        jmp   sent

line:   or    r0, r0
        bz    first_line
        addi  r6, 1
        bnz   look
        ld    r0, [HIGH]
        addi  r0, 1
        ld    r3, [HIGH_MASK]
        and   r0, r3
        st    r0, [HIGH]
        ld    r3, [LOG]
        st    r0, [r3+LOG_KIND]
        ldi   r0, 1
        jmp   loop                  ; without the look at a run: this turn is long enough
first_line:
        ldi   r0, 1
        jmp   look

; Fast read. The dummy byte takes the place of the first one, so the read seems to start one byte before, with nothing to change.
fast:   waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD
        ldi   r3, 0
        st    r3, LU.TXD
        tsti  r7, EV_SELECT
        bnz   cut
        mov   r4, r1
        shl   r4, r4
        addi  r4, -1
        ld    r1, [r0+BYTES]
        jmp   first
