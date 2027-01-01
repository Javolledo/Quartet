; CAN 2.0A and 2.0B controller. One thread, with can.v in its line unit.
; The line unit makes and checks bits, stuffing and CRC. This program moves words and decides what may follow.
;
; At 1 Mbit/s and 60 MHz a bit is 15 instructions. "Within the bit" marks what has to be done before the next sample point:
; at most 13 instructions after the waite that saw the last one. That is what stops the rate at 60 clocks per bit.
;
; Where this is not the standard:
; - An edge more than a quarter of a bit away from its place is ignored, and one within it is corrected completely.
; - A start bit in the third bit of the intermission makes us a receiver. We do not join the arbitration.
; - An error passive node leaves the 8 bits also after a frame that it received. It looks for the 6 equal bits of its flag only
;   from the third one on, and the first bit of its overload flag is recessive.
; - After a wrong CRC, a dominant CRC delimiter is answered after the acknowledge delimiter.

; Shared with the host: words of the page of the thread
.equ REQUEST, 0             ; 1: send the frame of LIST. Cleared when it was acknowledged
.equ TEC, 1                 ; error counters of the standard
.equ REC, 2
.equ HEAD, 3                ; address of the slot that is being received
.equ TAIL, 4                ; address of the last slot that the host has read
.equ DROPPED, 5             ; not 0: a good frame found no room
.equ ERRORS, 6
.equ LAST_ERROR, 7          ; what we were doing, see below
.equ GROUPS, 8              ; groups of 11 recessive bits before we take part
.equ FLAG, 9                ; an error flag: zeros, or ones when error passive
; Written once by the host, from the clock and the bit rate
.equ C_OFF, 10              ; values of CTRL
.equ C_LISTEN, 11
.equ C_SEND, 12
.equ C_TRAILER, 13
.equ C_RX5, 14
.equ C_RX8, 15
.equ C_RX9, 16
.equ C_RX15, 17
.equ C_RX16, 18
.equ BITS1, 19              ; clocks
.equ BITS5, 20
.equ BITS8, 21
.equ BITS11, 22
.equ P_TEC, 23              ; addresses
.equ P_REC, 24
.equ P_LIST, 25
.equ P_GOOD, 26
.equ P_DAMAGED, 27
.equ P_DELIMITER, 28
.equ MINUS_1, 29
.equ ACK_TAGS, 30           ; 0x8000 + STRICT + 1. Bit 15 is only for a branch
; LIST, 29 words from here on, and then
.equ BODY, 62               ; words of LIST from the DLC to the CRC delimiter
.equ KIND, 29               ; from LIST to K_RECEIVER, and from its second pair to 0x8000 + the words of the arbitration

; A slot of the ring: identifier, more identifier, control, 8 bytes, address of the next slot
.equ NEXT_SLOT, 11

; What we are doing, in osr: negative in the arbitration of our frame, or one of these. It is also the kind of an error
.equ K_RECEIVER, 0x28
.equ K_SENDER, 0x10
.equ K_ACK, 0x30            ; sender after the CRC
.equ IS_RECEIVER, 0x08
.equ IS_FRAME, 0x20         ; the frame is good when its end is
.equ ROLE, 0x18

.equ F_RXF, 2
.equ F_ERROR, 8             ; EV1. The next bit is already the first one of the flag, made by the eFPGA
.equ S_DOMINANT, 0x10       ; STAT: the last bit was dominant and not ours
.equ S_ERROR, 0x20          ; STAT: the last bit was an error
.equ STRICT, 0x10           ; tag: a dominant bit is an error
.equ PASSIVE, 0x80          ; tag: the first bit of a flag is recessive

        ld    r2, [GROUPS]
join:   ld    r0, [C_OFF]           ; the search for a start bit begins with these 11 bits
        st    r0, LU.CTRL
        ld    r0, [C_LISTEN]
        st    r0, LU.CTRL
        ld    r0, [BITS11]
        sync  r0
quiet:  ld    r0, LU.STAT
        tsti  r0, S_DOMINANT
        bnz   join
        bndue quiet
        djnz  r2, join
        call  state

; The deadline is after the second bit of the intermission. A dominant level before is an overload flag.
gap:    st    r3, LU.TXC            ; the tags while nothing is sent
        teste LU.EV0 | LU.RXF | LU.TXE      ; the acknowledge was one. And words from before bus-off
        ld    r2, [P_LIST]
        waite LU.EV1, to
        bnz   overload
        tsti  r3, PASSIVE
        bz    idle
        ld    r0, [BITS8]           ; error passive: leave 8 bits to the others
        sync  r0
        waite LU.EV0, to
        bnz   others
; From the deadline to the shifter within the bit, so a frame that waits starts right after the intermission
idle:   ld    r0, [REQUEST]
        addi  r0, 0
        bnz   ours
        jal   r1, settle
        teste LU.EV0
        bz    idle
        jmp   others
; The start bit follows the next sample point. If somebody else was first, the first TXE finds it.
ours:   jal   r0, pump
others: jal   r1, settle
        ld    osr, [r2+KIND]        ; r2 tells both apart

        ld    r1, [HEAD]
        call  word                  ; 11 bits of identifier, RTR or SRR, IDE
        st    r0, [r1]
        tsti  r0, 1
        bz    short
        ld    r4, [C_RX16]
        call  resize                ; 16 bits of identifier
        st    r0, [r1+1]
        ld    r4, [C_RX9]
        call  resize                ; 2 bits of identifier, RTR, r1, r0, DLC
        tsti  r0, 0x40
        jmp   control
short:  ld    r4, [C_RX5]
        call  resize                ; r0, DLC
        ld    r2, [r1]
        tsti  r2, 2
; Within the bit: the size of what follows the DLC. A remote frame has no data
control: st   r0, [r1+2]
        ld    r4, [C_RX15]
        bnz   crc
        andi  r0, 15
        bz    crc
        ld    r4, [C_RX8]
        st    r4, LU.CTRL
        mov   r2, r0
        cmpi  r2, 8
        bn    bytes
        ldi   r2, 8
bytes:  call  word
        st    r0, [r1+3]
        addi  r1, 1
        djnz  r2, bytes
        ld    r4, [C_RX15]
crc:    st    r4, LU.CTRL

; Within the bit: stop the stuffing, judge the CRC and give the acknowledge to the shifter, which starts in the next sample
; point. If a stuff bit follows, that is one bit too early, and the delimiter goes with it.
        ld    r0, [C_TRAILER]
        ldi   r1, 2                 ; delimiter 1, acknowledge 0
        ld    r2, [P_GOOD]
        ld    r4, [ACK_TAGS]
        or    r4, r3
        waite LU.RXF | LU.EV1, get
        tsti  isr, F_ERROR
        bnz   error
        ld    isr, LU.CRCH          ; before CTRL, which clears it
        st    r0, LU.CTRL
        addi  isr, 0
        bz    good
        ldi   r1, 3                 ; no acknowledge, but somebody else may give it
        ldi   r4, 1
good:   tstp  LU.LINE3, 1
        bnz   stuffed
        addi  r4, -1
stuffed: st   r4, LU.TXC
        st    r1, LU.TXD
        bn    trailer               ; good, and the next bit is already the delimiter: its tags are right
        tsti  r1, 1
        bz    between
        ld    r2, [P_DAMAGED]       ; the error comes after the acknowledge delimiter
        addi  osr, 1
        waite LU.TXE
        jmp   finish
between: st   r3, LU.TXC            ; for the stuff bit
trailer: call started
        jmp   finish

; The two dominant bits after the arbitration have started, and nobody took the last bit from us. So the bus is ours.
won:    ld    r0, [C_SEND]
        st    r0, LU.CTRL
        ldi   osr, K_SENDER
        ld    r4, [BODY]
        ld    r1, [C_TRAILER]
body:   call  send
        djnz  r4, body
        st    r1, LU.CTRL           ; within the bit: no stuffing after the CRC
        call  send                  ; and the acknowledge slot
        ldi   osr, K_ACK

; End of a frame, or of an error delimiter. The first word of the list has bits that must be recessive. In the second one a
; dominant bit is an overload flag. The last item is the time until the second bit of the intermission.
finish: call  send
        ld    r0, [C_LISTEN]
        st    r0, LU.CTRL
        call  send
        ld    r1, [r2]
        sync  r1
        ld    r0, LU.RXD            ; nothing old in it when the next frame starts
        cmpi  osr, K_ACK
        bnz   gap
        st    r4, [REQUEST]         ; 0, after the loop of the words
        jmp   gap

; What a good frame changes. This takes longer than a bit, and an error or an overload flag has to be answered within one. So
; it waits for the idle bus or for the start of a flag or a frame, where nothing can be wrong before the sixth bit.
settle: tsti  osr, IS_FRAME
        bz    settled
        ld    r4, [MINUS_1]
        call  count
        tsti  osr, IS_RECEIVER
        ldi   osr, IS_RECEIVER
        bz    sent
        ld    r4, [HEAD]
        ld    r4, [r4+NEXT_SLOT]
        ld    r0, [TAIL]
        cmp   r4, r0
        bz    full
        st    r4, [HEAD]
        notify 1
        jr    r1
full:   st    osr, [DROPPED]
sent:   notify 2
settled: jr   r1

; Next word received, in r0. Meanwhile the words of our own frame go out, as long as we are in the arbitration.
resize: st    r4, LU.CTRL           ; within the bit
word:   waite LU.RXF | LU.TXE | LU.EV1, get
        cmpi  isr, F_RXF
        bz    got
        bnn   error
        teste LU.EV0
        bnz   lost
        addi  osr, -1
        bnn   won
        jal   r0, pump              ; within the bit: RTR of an extended frame is a word of its own
        jmp   word
lost:   ldi   osr, K_RECEIVER       ; the eFPGA went silent in the bit that we lost
        jmp   word
got:    ld    r0, LU.RXD
        ret

; Next pair of a list: size and tags, data
pump:   ld    isr, [r2]
        or    isr, r3
        st    isr, LU.TXC
        ld    isr, [r2+1]
        st    isr, LU.TXD
        addi  r2, 2
        jr    r0

; The same, and waits until that word is on its way. STAT, because an error of the bit before comes one clock after TXE
send:   jal   r0, pump
started: waite LU.TXE | LU.EV1
        ld    r0, LU.STAT
        tsti  r0, S_ERROR
        bnz   error
        ret

; The eFPGA sends the first bit of the flag. The other 5 go to the shifter within the bit. The deadline is the last one of them.
flag:   ld    r0, [C_OFF]
        st    r0, LU.CTRL
        ld    r0, [C_LISTEN]
        st    r0, LU.CTRL
        addi  r3, 4                 ; 5 bits, with the tag
        st    r3, LU.TXC
        st    r1, LU.TXD
        addi  r3, -4
        waite LU.TXE                ; an old one, of a word that C_OFF dropped, is only 4 clocks too early
six:    ld    r0, [BITS5]
        sync  r0
        ret

overload: ldi r1, 0
        call  flag
        jmp   wait6
error:  ld    r1, [FLAG]
        call  flag
        st    osr, [LAST_ERROR]
        ld    r0, [ERRORS]
        addi  r0, 1
        st    r0, [ERRORS]
        notify 2
        ldi   r4, 1
        tsti  osr, IS_RECEIVER
        bnz   blame
        ldi   r4, 8
        cmpi  osr, K_ACK
        bn    blame
        bz    alone
        ldi   osr, K_SENDER
        teste LU.EV0                ; a recessive stuff bit lost in the arbitration is nobody's fault
        jmp   judge
alone:  tsti  r3, PASSIVE           ; nobody else on the bus: that does not lead to bus-off
judge:  bnz   spared
blame:  call  count
spared: andi  osr, ROLE

; Any flag ends after 6 equal bits. Our own dominant ones count as recessive in S_DOMINANT.
wait6:  ld    r2, [P_DELIMITER]
        teste LU.TXE | LU.EV1       ; what the flag left behind
        jal   r1, settle            ; the frame before an overload flag
        jmp   equal
again:  call  six
equal:  ld    isr, LU.STAT
same:   ld    r0, LU.STAT
        xor   r0, isr
        tsti  r0, S_DOMINANT
        bnz   again
        bndue same
        ld    r0, [BITS1]
        waitt r0
        waitt r0
        ld    r0, LU.STAT           ; the first bit after the flag
        tsti  r0, S_DOMINANT
        bz    finish
        ldi   r4, 8
        tsti  osr, IS_RECEIVER
        bnz   eight                 ; we were the first to see the error
wait8:  ld    r0, [BITS8]
        sync  r0
wait:   ld    r0, LU.STAT
        tsti  r0, S_DOMINANT
        bz    finish
        bndue wait
eight:  call  count
        jmp   wait8

; Adds r4 to the error counter of our role, but not below 0
count:  ld    r0, [P_TEC]
        tsti  osr, IS_RECEIVER
        bz    add
        ld    r0, [P_REC]
add:    ld    isr, [r0]
        add   isr, r4
        bnn   above
        ldi   isr, 0
above:  st    isr, [r0]
; r3 = tag of the error passive state
state:  ld    r0, [TEC]
        swap  r3, r0
        andi  r3, 255
        bnz   off
        cmpi  r0, 128
        bnn   passive
        ld    r0, [REC]
        cmpi  r0, 128
        ldi   r0, 0
        bn    active
        ldi   r3, 128               ; more says nothing, and a good frame has to take it to 127
        st    r3, [REC]
passive: ldi  r3, PASSIVE
        ldi   r0, 255
active: st    r0, [FLAG]
        ret

; Bus-off. The host clears TEC and REC, writes GROUPS and starts the thread again.
off:    ld    r0, [C_OFF]
        st    r0, LU.CTRL
        notify 2
halt:   jmp   halt
