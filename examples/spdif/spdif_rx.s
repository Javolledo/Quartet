; S/PDIF receiver. One thread, with spdif_rx.v in its line unit.
; Every subframe is two words: [preamble code in bits 0-3, slots 4-15] and [slots 16-31]. EV0 is set when the word is a
; first word, so no disturbance can leave the two out of step for longer than the subframes that it hits.
; Good frames go raw into the ring: left first, left second, right first, right second. A frame with a bad subframe is
; left out. Words without a good frame for TIMEOUT clocks: the thread tries the next setting of the bit timer.

.equ RX_HEAD, 0         ; thread: words put in the ring, 4 per frame
.equ RX_TAIL, 1         ; host: words taken
.equ LOST, 2            ; frames dropped because the ring was full
.equ BAD, 3             ; words dropped: parity, length, preamble or order
.equ LOCK, 4            ; 0 = no signal, else the setting that has it: 1, 3 or 5
.equ CTRL_ON, 5
.equ MARK, 6            ; BAD at the last good frame, or when the setting began
.equ SETTINGS, 8        ; three pairs of DIV and MID
.equ RING, 128          ; 128 words = 32 frames, up to the end of the page
.equ TIMEOUT, 30000     ; 500 us. At 32 kHz a frame lasts 31 us
.equ QUIET, 6000        ; 100 us without a word: there is no signal
.equ GARBAGE, 8         ; bad subframes that mean that the words are not those of a signal read right

; r0 TIMEOUT, r1 first word that waits for its second one (0 = none), r2 r3 work, r4 RX_HEAD,
; r5 1 = the left subframe is in the ring, 2 = the frame is being dropped, r6 0xFFF0, r7 setting (0, 2 or 4)
        ldi   r0, 0
        st    r0, LU.CTRL
        st    r0, [LOCK]
        ld    r0, [CTRL_ON]
        st    r0, LU.CTRL
        ld    r0, LU.RXD            ; nothing of the last run
        teste LU.EV0 | LU.RXF
        ld    r4, [RX_HEAD]
        li    r2, 0xFFFC            ; a stop can have come between two words of a frame
        and   r4, r2
        li    r0, TIMEOUT
        li    r6, 0xFFF0
        ldi   r7, 0

setup:  mov   r3, r7
        addi  r3, SETTINGS
        own   r3, r3
        ld    r2, [r3]
        st    r2, LU.DIV
        ld    r2, [r3+1]
        st    r2, LU.MID
        ldi   r1, 0
        ldi   r5, 0
        ld    r2, [BAD]
        st    r2, [MARK]
        sync  r0

wait:   waite LU.RXF, to
        bz    silent
        teste LU.EV0                ; at once. After a second word the next preamble raises it 8 UI later, 39 clocks
        bnz   first                 ; at 96 kHz, but 4 UI later, 19 clocks, when a short pulse in it adds two edges.
                                    ; Who looks later takes that second word for a first one

; second word
        bdue  late_2                ; words, but no good frame for too long
take:   ld    r3, LU.RXD
        ld    r2, LU.STAT           ; bits 15:12: bits of the word, less one. After RXD: a short word that comes in
                                    ; between then gives its length, not the full one of the word before it
        swap  r2, r2
        andi  r2, 0xF0
        cmpi  r2, 0xF0
        bnz   bad
        cmpi  r1, 0
        bz    bad                   ; without a first word
        mov   r2, r1
        and   r2, r6
        xor   r2, r3
        par   r2, r2                ; slots 4 to 31 have even parity
        bnz   bad
        mov   r2, r1
        andi  r2, 0x0F
        cmpi  r2, 5                 ; W: right
        bz    right

        ld    r2, [RX_TAIL]         ; left: is there room for the frame?
        sub   r2, r4
        addi  r2, 124               ; negative when more than 124 words are in use
        bn    full
        mov   r2, r4
        andi  r2, 127
        addi  r2, -128              ; own takes the low byte: this adds RING
        own   r2, r2
        st    r1, [r2]
        st    r3, [r2+1]
        ldi   r5, 1
        ldi   r1, 0
        jmp   wait

right:  cmpi  r5, 1
        bnz   no_left
        mov   r2, r4
        andi  r2, 127
        addi  r2, -126              ; RING + 2
        own   r2, r2
        st    r1, [r2]
        st    r3, [r2+1]
        ld    r2, LU.STAT           ; a subframe that was too long has left a bit, which the preamble has cut off:
        tsti  r2, 8                 ; a word that nobody has read
        bz    commit
        swap  r2, r2
        andi  r2, 0xF0
        cmpi  r2, 0xF0              ; not a full one (a thread that is late finds the next first word here)
        bnz   long
commit: addi  r4, 4
        st    r4, [RX_HEAD]
        ldi   r5, 0
        ldi   r1, 0
good:   sync  r0
        ld    r2, [BAD]
        st    r2, [MARK]
        mov   r2, r7
        addi  r2, 1
        st    r2, [LOCK]
        jmp   wait

long:   ld    r2, LU.RXD
        jmp   bad
full:   ld    r2, [LOST]
        addi  r2, 1
        st    r2, [LOST]
        ldi   r5, 2
        ldi   r1, 0
        jmp   good                  ; a good signal all the same
no_left:
        cmpi  r5, 2                 ; the right subframe of a frame that was dropped
        bnz   bad
        ldi   r5, 0
        ldi   r1, 0
        jmp   wait

first:  bdue  late_1
take_1: ld    r1, LU.RXD
        ld    r2, LU.STAT
        swap  r2, r2
        andi  r2, 0xF0
        cmpi  r2, 0xF0
        bnz   bad
        mov   r2, r1
        andi  r2, 0x0F
        cmpi  r2, 5                 ; W
        bz    wait
        ldi   r5, 0                 ; a left subframe starts a new frame
        cmpi  r2, 7                 ; M
        bz    wait
        cmpi  r2, 9                 ; B
        bz    wait
bad:    ld    r2, [BAD]
        addi  r2, 1
        st    r2, [BAD]
        ldi   r1, 0
        ldi   r5, 0
        jmp   wait

; The time is over between two words. If no word comes, there is no signal: keep the setting, so that the same source
; is read at once when it is back. If words come and many were bad, this setting does not read the signal. If words come
; and few were bad, the source is back after a pause.
silent: ldi   r2, 0
        st    r2, [LOCK]
        li    r2, QUIET
        sync  r2
        waite LU.RXF, to
        bz    gone
        teste LU.EV0
        bnz   late_1
late_2: jal   r1, late
        ldi   r1, 0
        jmp   take
late_1: jal   r1, late
        jmp   take_1
gone:   waite LU.RXF                ; a first word: after a pause the first edge always begins a preamble
        teste LU.EV0
        jal   r1, fresh
        jmp   take_1

; The same question with a word in RXD. r1 is where to go on.
late:   ld    r2, [BAD]
        ld    r3, [MARK]
        sub   r2, r3
        cmpi  r2, GARBAGE
        bnn   wrong
fresh:  ld    r2, [BAD]
        st    r2, [MARK]
        ldi   r5, 0
        sync  r0
        jr    r1
wrong:  ldi   r2, 0
        st    r2, [LOCK]
        addi  r7, 2
        cmpi  r7, 6
        bnz   setup
        ldi   r7, 0
        jmp   setup
