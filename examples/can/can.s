; CAN 2.0A and 2.0B controller. One thread, with can.v in its line unit.
; The line unit makes and checks bits, stuffing and CRC. This program moves words and decides what may follow.
;
; At 1 Mbit/s and 60 MHz a bit is 15 instructions. "Within the bit" marks what has to be done before the next sample point:
; at most 13 instructions after the waite that saw the last one. That is what stops the rate at 60 clocks per bit.
; The next waite has to come within 17, because the next bit can be an error too. Then what it is late adds to the time of the
; answer, so an error flag takes only 11.
;
; Where this is not the standard:
; - An edge more than a quarter of a bit away from its place is ignored, and one within it is corrected completely.
; - A start bit in the third bit of the intermission makes us a receiver. We do not join the arbitration.
; - An error passive node leaves the 8 bits also after a frame that it received. Above 500 kbit/s it looks for the 6 equal bits of
;   its flag not from the first one on, but from the second (800 kbit/s) or the third (1 Mbit/s).
; - Above 250 kbit/s an overload flag of an error passive node starts late: 0.15 of a bit at 500 kbit/s, 0.4 at 800, 0.6 at 1 Mbit/s.
;   Also when the frame just before it made the node active again.
; - We do not count an error when the bus stays recessive in our own dominant flag.
; - Above 800 kbit/s, when others hold the bus for 8 or 16 bits more than our flag, our delimiter is up to 2 bits too long. On a
;   healthy bus it is 6 bits more at most.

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
.equ FLAG, 9                ; TXC of an error flag: see `flag`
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
.equ BITS10, 27             ; from the program's last look at a dominant bit to half a bit after the 11th recessive one
.equ P_TEC, 23              ; addresses
.equ P_REC, 24
.equ P_LIST, 25
.equ P_GOOD, 26
.equ P_DELIMITER, 28
.equ C_ZEROS, 29            ; TXC of 5 dominant bits
.equ BITS7, 30              ; clocks
.equ BITS6, 31
; LIST, 29 words from here on, and then
.equ BODY, 62               ; words of LIST from the DLC to the CRC delimiter
.equ KIND, 29               ; from LIST to K_RECEIVER, and from its second pair to the words of the arbitration + 1
.equ ALL_ONES, 33           ; from LIST, and from its second pair, to the data of a pair at P_GOOD: 0xFFFF

.equ GOOD_WORDS, 5          ; of the list at P_GOOD

; A slot of the ring: identifier, more identifier, control, 8 bytes, address of the next slot
.equ NEXT_SLOT, 11

; What we are doing, in osr: in the arbitration of our frame the words that are left, or one of these. It is also the kind of an
; error. The order counts: arbitration, K_SENDER, K_ACK
.equ K_RECEIVER, 0x30       ; as a tag it is STRICT
.equ K_SENDER, 0x08
.equ K_ACK, 0x2A            ; sender from the acknowledge slot on
.equ IS_RECEIVER, 0x10
.equ IS_FRAME, 0x20         ; the frame is good when its end is
.equ ROLE, 0x18
.equ ALONE, 0x02            ; nobody gave the acknowledge

.equ F_RXF, 2               ; flags
.equ F_LOST, 4
.equ F_ERROR, 8
.equ S_DOMINANT, 0x10       ; STAT: the last bit was dominant and not ours
.equ S_ERROR, 0x20          ; STAT: the last bit was an error
.equ STRICT, 0x10           ; tag: a dominant bit is an error
.equ PASSIVE, 0x80          ; tag: the first bit of a flag is recessive

        ld    r4, [GROUPS]
join:   st    r3, LU.TXC            ; no tag of a frame that a stop has cut
        ld    r1, [C_OFF]
        ld    r2, [C_LISTEN]
; On a full bus there are exactly 11 recessive bits between two frames, and the next one can already be for us. So the deadline is
; between the 11th one and the sample point of a start bit, and the loop is short enough for that.
busy:   ld    r0, [BITS10]
free:   st    r1, LU.CTRL           ; the search for a start bit begins again
        st    r2, LU.CTRL
        sync  r0
        teste LU.TXE | LU.EV0 | LU.EV1      ; not after the 11 bits, where EV0 can be that start bit
quiet:  ld    isr, LU.STAT
        tsti  isr, S_DOMINANT
        bnz   busy
        bndue quiet
        ld    r0, [BITS11]
        djnz  r4, free
        call  count                 ; adds 0. But if the thread was stopped in a frame, that one is forgotten

; The deadline is after the second bit of the intermission. A dominant level before is an overload flag.
gap:    st    r3, LU.TXC            ; the tags while nothing is sent
        ld    r0, LU.RXD            ; nobody has read it if the thread was stopped, or after an acknowledge. Clears RXF too
        ld    r2, [P_LIST]
        ld    r0, [REQUEST]
        waite LU.EV1, to
        bnz   overload
        tsti  r3, PASSIVE
        bz    look
        ld    r0, [BITS8]           ; error passive: leave 8 bits to the others
        sync  r0
; Nobody has sent anything yet, and neither do we. In this loop the deadline is always due
calm:   waite LU.EV0, to
        bnz   others
        jal   r1, settle
        ld    r0, [REQUEST]
; From the deadline to the shifter within the bit, so a frame that waits starts right after the intermission
look:   djnz  r0, calm
; The start bit follows the next sample point. If somebody else was first, `word` finds it.
        jal   r0, pump
others: jal   r1, settle
        ld    osr, [r2+KIND]        ; r2 tells both apart
        ld    r4, [C_RX8]           ; here, because after the DLC there is no time for it

; After each word the program has to wait again within a bit, because the next bit can be a stuff bit that is wrong.
        ld    r1, [HEAD]
        call  word                  ; 11 bits of identifier, RTR or SRR, IDE
        st    r0, [r1]
        tsti  r0, 1
        bz    short
        ld    r0, [C_RX16]
        call  resize                ; 16 bits of identifier
        st    r0, [r1+1]
        ld    r0, [C_RX9]
        call  resize                ; 2 bits of identifier, RTR, r1, r0, DLC
        tsti  r0, 0x40
        jmp   control
short:  ld    r0, [C_RX5]
        call  resize                ; r0, DLC
        ld    isr, [r1]
        tsti  isr, 2
; Within the bit: the size of what follows the DLC, and only then the rest. A remote frame has no data
control: st   r0, [r1+2]
        bnz   crc
        andi  r0, 15                ; the DLC
        bz    crc
        st    r4, LU.CTRL
        mov   r2, r0
bytes:  call  word
        st    r0, [r1+3]
        addi  r1, 1
        cmpi  r2, 8                 ; before the loop there is no time for it
        bn    fewer
        ldi   r2, 8                 ; 9 to 15 also mean 8 bytes
fewer:  djnz  r2, bytes
crc:    ld    isr, [C_RX15]
        st    isr, LU.CTRL

; A stuff bit after the CRC belongs to it: wait until it has passed, with the checks of the stuffing still on. Then, within the bit:
; stop the stuffing, judge the CRC, and give the acknowledge to the shifter, which starts at the sample point of the delimiter.
        ld    r1, [C_TRAILER]
        or    osr, r3               ; now it also is the tag for the CRC delimiter
        st    r3, LU.TXC            ; one bit without tags, for the acknowledge, also if we have lost the arbitration
        waite LU.RXF | LU.EV1
        waitp LU.LINE3, 0
        ld    r0, LU.STAT           ; the same as `check`, but that takes too long here
        tsti  r0, S_ERROR
        bnz   error
        ld    isr, LU.CRCH          ; before CTRL, which clears it
        st    r1, LU.CTRL
        addi  isr, 0
        ld    r2, [P_GOOD]
        bz    answer
        addi  r2, GOOD_WORDS        ; the list of a damaged one: the error comes after the acknowledge delimiter
        addi  osr, 1
answer: st    osr, LU.TXD           ; its lowest bit, without tags: 0 is our acknowledge, and with a 1 somebody else may give it
        st    osr, LU.TXC           ; for the delimiter
; A faster node can acknowledge first, and then this bit is shorter. So the next word takes 11 instructions, without `check`
        waite LU.TXE
        teste LU.EV1                ; an error of the delimiter comes one clock later
        bnz   error
finish: ld    r1, [C_LISTEN]
        jmp   ending

; Next word received, in r0. Meanwhile the words of our own frame go out, as long as we are in the arbitration.
; A lost bit has a flag of its own here, because an error in the next bit already is the error of a receiver. The level in STAT tells
; it too: it comes one clock after RXF and TXE, it stays for the whole frame, and a receiver has it always. So a TXE of a word that
; was on its way when we lost means nothing.
resize: st    r0, LU.CTRL           ; within the bit
        ld    r0, LU.STAT           ; the bit that completed the word can be the lost one
        tsti  r0, S_DOMINANT
        bz    word
lost:   ldi   osr, K_RECEIVER       ; the eFPGA went silent in the bit that we lost
        teste LU.EV0
        jmp   word
next:   jal   r0, pump              ; within two bits: no word of the arbitration is shorter
word:   waite LU.RXF | LU.TXE | LU.EV0 | LU.EV1, get
        tsti  isr, F_RXF
        bnz   got
        tsti  isr, F_ERROR
        bnz   error
        ld    r0, LU.STAT
        tsti  r0, S_DOMINANT
        bnz   lost
        djnz  osr, next

; The two dominant bits after the arbitration have started, and nobody took the last bit from us. So the bus is ours.
won:    ld    r0, [C_SEND]
        st    r0, LU.CTRL
        ldi   osr, K_SENDER
        ld    r4, [BODY]
        ld    r1, [C_LISTEN]        ; here, because between the next short words there is no time for it
        waitp LU.LINE3, 0           ; a stuff bit before the first of those two can be wrong, and `send` would see it too late
        call  check
body:   call  send
        djnz  r4, body
        st    r1, LU.CTRL           ; within the bit: no stuffing after the CRC, and the search for the next start bit
        call  send                  ; and the acknowledge slot
        ldi   osr, K_ACK

; End of a frame, or of an error delimiter. The first word of the list has bits that must be recessive. In the second one a
; dominant bit is an overload flag. The last item is the time until the second bit of the intermission.
ending: call  send
        st    r1, LU.CTRL           ; for a receiver. A sender has it already
        call  send
        ld    r1, [r2]
        sync  r1
        teste LU.EV0                ; our acknowledge raised it
        cmpi  osr, K_ACK
        bnz   gap
        st    r4, [REQUEST]         ; 0, after the loop of the words
        jmp   gap

; What a good frame changes. This takes longer than a bit, and an error or an overload flag has to be answered within one. So
; it waits for the idle bus or for the start of a flag or a frame, where nothing can be wrong before the sixth bit.
settle: tsti  osr, IS_FRAME
        bz    settled
        ld    r4, [r2+ALL_ONES]     ; -1
        call  count
        tsti  osr, IS_RECEIVER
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
        waite LU.TXE | LU.EV1
check:  ld    r0, LU.STAT
        tsti  r0, S_ERROR
        bnz   error
        ret

; The eFPGA sends the first bit of the flag. The other 5 go to the shifter within the bit. The deadline is half a bit
; after the sample point of the last one, where neither a late edge nor the time of a loop takes it to another bit.
; No `call`: an error has no time for it. z tells both apart, and nothing up to the branch changes it.
overload: ld  r1, [C_ZEROS]
        cmp   r1, r1
        jmp   flag
error:  ld    r1, [FLAG]            ; always comes from a `bnz`
flag:   ld    r0, [C_OFF]
        st    r0, LU.CTRL
        ld    r0, [C_LISTEN]
        st    r0, LU.CTRL
        st    r1, LU.TXC
        st    r0, LU.TXD            ; five ones. With the CRC in their place they are zeros, because C_LISTEN clears it
        ld    r0, [BITS6]           ; from here, because the next TXE can be an old one, of a word that C_OFF dropped
        sync  r0
        bz    pause
        st    osr, [LAST_ERROR]
        ld    r0, [ERRORS]
        addi  r0, 1
        st    r0, [ERRORS]
        notify 2
        ldi   r4, 1
        tsti  osr, IS_RECEIVER
        bnz   blame
        ldi   r4, 8
        cmpi  osr, K_SENDER
        bz    blame
        bnn   alone
        ldi   osr, K_SENDER
        tsti  isr, F_LOST           ; a recessive stuff bit lost in the arbitration is nobody's fault. The flags of `word`: both in one bit
        bnz   wait6
blame:  call  count
        jmp   wait6
; An error passive node that is alone on the bus does not go to bus-off, unless somebody moves the bus during its flag: now, or
; later in `again`. The last word from `pump` has PASSIVE set only during the acknowledge slot.
alone:  ld    r1, LU.STAT
        tsti  r1, S_DOMINANT
        bnz   blame
        and   isr, r3
        bz    blame
        andi  osr, ROLE + ALONE
        jmp   level

pause:  jal   r1, settle            ; the frame before
        andi  osr, ROLE             ; no longer ALONE: an overload flag costs nothing

; Any flag ends after 6 equal bits. Our own dominant ones count as recessive in S_DOMINANT. r1 has the level.
wait6:  ld    r1, LU.STAT           ; not earlier: a change that is seen late would put the deadline too late
level:  ld    r2, [P_DELIMITER]
        jmp   same
again:  ld    r0, [BITS5]
        sync  r0
        ld    r1, LU.STAT
        tsti  osr, ALONE
        bz    same
        call  count                 ; r4 still is 8
same:   ld    r0, LU.STAT
        xor   r0, r1
        tsti  r0, S_DOMINANT
        bnz   again
        bndue same
        teste LU.TXE | LU.EV1       ; what the flag left behind
        ld    r0, [BITS1]
        waitt r0
        ld    r0, [BITS7]
        cmpi  r4, 1                 ; only a receiver after its error flag
        ldi   r4, 8
        waitt r0
        bnz   wait
        ld    r0, LU.STAT           ; the first bit after the flag. If it is dominant, we were the first to see the error
        tsti  r0, S_DOMINANT
        bz    finish
eight:  call  count
; The deadline is half a bit after the 8th bit that follows the flag, and then after every 8th one
wait:   ld    r0, LU.STAT
        tsti  r0, S_DOMINANT
        bz    finish
        bndue wait
        ld    r0, [BITS8]
        waitt r0
        jmp   eight

; Adds r4 to the error counter of our role, but not below 0. Of what we were doing only the role is left
count:  andi  osr, ROLE
        ld    r0, [P_TEC]
        tsti  osr, IS_RECEIVER
        bz    add
        ld    r0, [P_REC]
add:    ld    isr, [r0]
        add   isr, r4
        bnn   above
        ldi   isr, 0
above:  st    isr, [r0]
; r3 = tag of the error passive state. In bus-off it does not return: the host clears TEC and REC, writes GROUPS and starts the thread again
state:  ld    r0, [TEC]
        swap  r3, r0
        andi  r3, 255
        bnz   join
        ld    isr, [REC]
        cmpi  isr, 128
        bn    low
        ldi   r3, 128               ; more says nothing, and a good frame has to take it to 127
        st    r3, [REC]
low:    or    r3, r0
        andi  r3, PASSIVE           ; 128, the limit itself
        ld    r0, [C_ZEROS]
        sub   r0, r3                ; the tag in place of the CRC: five ones
        st    r0, [FLAG]
        ret

