; CAN 2.0A and 2.0B controller. One thread, with can.v in its line unit.
; The line unit makes and checks bits, stuffing and CRC. This program moves words and decides what may follow.
;
; At 1 Mbit/s and 60 MHz a bit is 15 instructions. "Within the bit" marks what has to be done before the next sample point:
; at most 13 instructions after the waite that saw the last one, and 12 if the edge of a fast node can make the bit shorter. That is
; what stops the rate at 60 clocks per bit.
; The next bit can be an error too. So the way from one waite to the next one and the way from there to the shifter with the flag have
; 28 instructions together. The flag takes 10 or 11 of them, and 12 from the wait in the intermission.
;
; Where this is not the standard:
; - An edge more than a quarter of a bit away from its place is ignored, and one within it is corrected completely. The README has
;   what that leaves for the delay of the bus.
; - A start bit in the third bit of the intermission makes us a receiver. We do not join the arbitration.
; - An error passive node leaves the 8 bits also after a frame that it received.
; - If the chip does not see its own start bit, the flag comes up to one bit late above 600 kbit/s, and two right after a good frame.
; - At 1 Mbit/s an error passive node can take the first bit after its own flag for a recessive one, if the edge in it is late by more
;   than 0.1 of a bit. And in some phases its delimiter is one bit longer, so a dominant bit 8 of it is an error there.
; - Someone pulls the bus down in the second bit of the intermission, more than half a bit late at 1 Mbit/s, 0.6 at 800 kbit/s or 0.7 at
;   667 kbit/s: the overload flag of an error active node is then one bit and no more. At 500 kbit/s and below it always has its 6 bits.
;   That of an error passive node begins up to 0.7 of a bit later than it should.
; - At 952 kbit/s and above, error active: if somebody else is dominant up to a quarter of a bit before our flag for a wrong CRC, bits 2 to 6 of
;   the flag come one bit late, or not at all while the other one holds the bus.
; - If the 8 dominant bits after a flag take us to bus-off, and the next flag of somebody begins in bit 8 after it or in the intermission, we are
;   dominant for up to 1.6 us more. Then we are silent. This one is a fault: CAN-14 in verif/random/faults.
; - Bits of our own dominant flag that stay recessive are not errors. The flag goes on until its last bit is on the bus, and only if that
;   takes more than some 20 bits it is an error.

; Shared with the host: words of the page of the thread
.equ REQUEST, 0             ; 1: send the frame of LIST. Anything else when it was acknowledged
.equ GROUPS, 1              ; groups of 11 recessive bits before we take part
.equ FLAG, 2                ; TXC of an error flag: see `flag`
.equ HEAD, 3                ; address of the slot that is being received
.equ TAIL, 4                ; address of the last slot that the host has read
.equ DROPPED, 5             ; not 0: a good frame found no room
.equ ERRORS, 6
.equ TEC, 7                 ; error counters of the standard. The role in osr is their place
.equ REC, 8
.equ LAST_ERROR, 9          ; what we were doing, see below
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
.equ C_ZEROS, 19            ; TXC of 5 dominant bits
.equ BIT, 20                ; clocks. From a look at a bit to the next look, behind the sample point of the next one
.equ BITS8, 21
.equ FIRST, 21               ; from the place of a counter + 1 or + 8 to BITS7 - BITS8 or to BITS7: see `six`
.equ BITS10, 23             ; from the program's last look at a dominant bit to half a bit after the 11th recessive one
.equ BITS11, 24
.equ P_LIST, 25             ; addresses
.equ P_GOOD, 26             ; even
.equ P_DELIMITER, 27
.equ ONES, 28               ; 0xFFFF
.equ BITS1, 30              ; from the end of a flag to the next sample point. In between, 29: BITS7
.equ C_OVERLOAD, 31         ; the same as C_ZEROS, with the tag OVERLOAD
; LIST, 29 words from here on, and then
.equ BODY, 62               ; words of LIST from the DLC to the CRC delimiter, minus one
.equ KIND, 29               ; from LIST to K_RECEIVER, and from its second pair to the words of the arbitration + 1

.equ DAMAGED, 5             ; from the list at P_GOOD to the one of a frame with a wrong CRC. Odd

; A slot of the ring: identifier, more identifier, control, 8 bytes, address of the next slot
.equ NEXT_SLOT, 11

; What we are doing, in osr: in the arbitration of our frame the words that are left, or one of these. It is also the kind of an
; error. The order counts: arbitration, K_SENDER, K_ACK
.equ K_SENDER, 0x07         ; TEC
.equ K_ACK, 0x37            ; sender from the acknowledge slot on
.equ K_RECEIVER, 0x38       ; REC. As a tag it is STRICT
.equ IS_RECEIVER, 0x08
.equ IS_FRAME, 0x20         ; the frame is good when its end is
.equ ROLE, 0x0F

.equ S_FLAG, 0x23           ; STAT: a word is being sent or waits, or the last bit was an error
.equ S_UNREAD, 0x08         ; a word was received
.equ S_DOMINANT, 0x10       ; the last bit was dominant and not ours
.equ S_ERROR, 0x20          ; the last bit was an error
.equ S_REMOTE, 0x40         ; RXS after the DLC, in both formats: RTR
.equ STRICT, 0x10           ; tag: a dominant bit is an error
.equ OVERLOAD, 0x20         ; the tag that the eFPGA does not use: this is an overload flag
.equ PASSIVE, 0x80          ; tag: the first bit of a flag is recessive

        ld    r4, [GROUPS]
join:   ld    r1, [C_OFF]
        st    r1, LU.TXC            ; its only tag is PASSIVE: the eFPGA may still have the error that took us to bus-off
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
        andi  osr, ROLE             ; if the thread was stopped in a frame, that one is forgotten
        jal   r1, settled
        jmp   gap

; Next word received, in r0. Meanwhile the words of our own frame go out, as long as we are in the arbitration.
; A lost bit ends the wait here, because an error in the next bit already is the error of a receiver. Its level stays for the whole
; frame. The levels in STAT come one clock after RXF and TXE, so a look at them after the wait misses nothing.
resize: st    r0, LU.CTRL           ; within the bit
first:  tsti  isr, S_DOMINANT       ; the bit that completed the word can be the lost one
        bz    enter
lost:   ldi   osr, K_RECEIVER       ; the eFPGA went silent in the bit that we lost
        or    osr, r3               ; it also is the tag for the CRC delimiter
; A receiver looks only for its words and for errors. So what the loss leaves behind does not delay the flag for an error right after it.
next:   waite LU.RXF | LU.EV1
        ld    isr, LU.STAT
        tsti  isr, S_ERROR          ; first, because it can be in the bit that completed the word
        bnz   error
got:    ld    r0, LU.RXD
        ret

enter:  jal   r0, word              ; r0 is the next line, and `pump` returns there
word:   waite LU.RXF | LU.TXE | LU.EV0 | LU.EV1
        ld    isr, LU.STAT
        tsti  isr, S_ERROR          ; first, as in `next`
        bnz   error
        tsti  isr, S_UNREAD
        bnz   got
        tsti  isr, S_DOMINANT
        bnz   lost
        djnz  osr, pump             ; within two bits: no word of the arbitration is shorter

; The two dominant bits after the arbitration have started, and nobody took the last bit from us. So the bus is ours.
        call  send                  ; first, because those two can be errors
        ld    r0, [C_SEND]
        st    r0, LU.CTRL
        ldi   osr, K_SENDER
        ld    r1, [C_LISTEN]        ; here, because between the next short words there is no time for it
body:   call  send
        djnz  r4, body
        st    r1, LU.CTRL           ; within the bit: no stuffing after the CRC, and the search for the next start bit
        call  send                  ; and the acknowledge slot
        ldi   osr, K_ACK

; End of a frame, or of an error delimiter. The first word of the list has bits that must be recessive. In the second one a
; dominant bit is an overload flag. The last item is the time until the second bit of the intermission.
ending: jal   r0, pump              ; not `send`, which takes one more
        call  loaded
        ld    isr, [r2]             ; without PASSIVE: an overload flag is dominant in every state
        jal   r0, bare
        ld    r1, [r2]              ; for `gap`. There is no time for these three after the next wait
        ld    r4, [BITS8]
        teste LU.EV0                ; the acknowledge of the others raised it
        call  loaded
        cmpi  osr, K_ACK
        bnz   gap
        st    osr, [REQUEST]        ; not 1

; The deadline is after the second bit of the intermission. A dominant level before is an overload flag, and raises EV0 as well.
gap:    st    r3, LU.TXC            ; the tags while nothing is sent
        ld    r0, LU.RXD            ; nobody has read it if the thread was stopped, or after an acknowledge. Clears RXF too
        ld    r2, [P_LIST]
        tsti  r3, PASSIVE
        bnz   later
        sync  r1                    ; after `join` that is not a time, but a short one
again:  ld    r0, [REQUEST]
        waite LU.EV0, to
        bnz   others
; From the deadline to the shifter within the bit, so a frame that waits starts right after the intermission
look:   djnz  r0, calm
; The start bit follows the next sample point. If somebody else was first, `word` finds it.
        jal   r0, pump
        tsti  osr, IS_FRAME
        bz    begin
others: teste LU.EV1                ; no error: a start bit
        bnz   overload
        jal   r1, settle            ; for a receiver always, because REC has to be below 129 before a good frame takes 1 from it
begin:  ld    osr, [r2+KIND]        ; r2 tells both apart
        teste LU.EV1                ; our start bit is an error if the chip does not see it, and `settle` can be longer than that bit
        bnz   error
        ld    r4, [BODY]            ; here, because between the first words there is no time for it

; After each word the program has to wait again within a bit, because the next bit can be a stuff bit that is wrong.
        ld    r1, [HEAD]
        call  enter                 ; 11 bits of identifier, RTR or SRR, IDE
        st    r0, [r1]
        tsti  r0, 1
        bz    short
        ld    r0, [C_RX16]
        st    r0, LU.CTRL           ; here, because the edge after IDE can make this bit shorter
        call  first                 ; 16 bits of identifier
        st    r0, [r1+1]
        ld    r0, [C_RX9]           ; 2 bits of identifier, RTR, r1, r0, DLC
        jmp   last
short:  ld    r0, [C_RX5]           ; r0, DLC
last:   call  resize
; Within the bit: the size of what follows the DLC, and only then the rest. RXS still has the bits before this word, so RTR is in the
; same place in both formats. A remote frame has no data
        ld    r2, LU.RXS
        andi  r2, S_REMOTE | 15
        bz    crc
        cmpi  r2, 16
        bnn   crc
        ld    isr, [C_RX8]
        st    isr, LU.CTRL
bytes:  st    r0, [r1+2]            ; the DLC, and then the byte before
        addi  r1, 1
        call  next
        cmpi  r2, 8                 ; before the loop there is no time for it
        bn    fewer
        ldi   r2, 8                 ; 9 to 15 also mean 8 bytes
fewer:  djnz  r2, bytes
crc:    ld    isr, [C_RX15]
        st    isr, LU.CTRL
        st    r0, [r1+2]            ; the last byte, or the DLC if there are no data

; A stuff bit after the CRC belongs to it: wait until it has passed, with the checks of the stuffing still on. Then, within the bit:
; stop the stuffing, judge the CRC, and give the acknowledge to the shifter, which starts at the sample point of the delimiter.
        ld    r1, [C_TRAILER]
        st    r3, LU.TXC            ; one bit without tags, for the acknowledge, also if we have lost the arbitration
        teste LU.TXE                ; of a word that was on its way when we lost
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
        addi  r2, DAMAGED           ; the error comes after the acknowledge delimiter
        addi  osr, -IS_FRAME
answer: st    r2, LU.TXD            ; its lowest bit, without tags: 0 is our acknowledge, and with a 1 somebody else may give it
        st    osr, LU.TXC           ; for the delimiter
        ld    r1, [C_LISTEN]
        st    r1, LU.CTRL           ; the search for the next start bit. Only from C_TRAILER it begins again
; A faster node can acknowledge first, and then this bit is shorter. So the way to the next word has nothing else in it
        call  loaded
        jmp   ending

; What a good frame changes. This takes longer than a bit, and an error or an overload flag has to be answered within one. So
; it waits for the idle bus or for the start of a flag or a frame, where nothing can be wrong before the sixth bit, but for a start bit
; of our own.
settle: tsti  osr, IS_FRAME
        bz    settled
        ld    r4, [ONES]            ; -1
        call  count
        ldi   r4, 8                 ; for `over`
        tsti  osr, IS_RECEIVER
        bz    sent
        ld    r0, [HEAD]
        ld    r0, [r0+NEXT_SLOT]
        ld    isr, [TAIL]
        cmp   r0, isr
        bz    full
        st    r0, [HEAD]
        notify 1
        jmp   settled
full:   st    osr, [DROPPED]
sent:   notify 2
; The state from both counters. In bus-off it does not return: the host clears them, writes GROUPS and starts the thread again
settled: ld   r3, [TEC]
        swap  r0, r3
        andi  r0, 255
        bnz   join
        ld    isr, [REC]
        cmpi  isr, 128
        bn    low
        ldi   isr, 128              ; more says nothing, and a good frame has to take it to 127
        st    isr, [REC]
low:    call  mix
        jr    r1

; Nobody has sent anything yet, and neither do we. In this loop the deadline is always due. The first look at the events is soon
; after that deadline, because a late edge in the second bit of the intermission moves the end of that bit behind it.
; An error passive node leaves 8 bits more to the others. It comes in here, so the host can take its frame back until then.
later:  add   r1, r4
        sync  r1
calm:   waite LU.EV0, to
        bnz   others
        jal   r1, settle
        jmp   again

; Next pair of a list: size and tags, data
pump:   ld    isr, [r2]
        or    isr, r3
bare:   st    isr, LU.TXC
        ld    isr, [r2+1]
        st    isr, LU.TXD
        addi  r2, 2
        jr    r0

; The same, and waits until that word is on its way. STAT, because an error of the bit before comes one clock after TXE
send:   jal   r0, pump
loaded: waite LU.TXE | LU.EV1
check:  ld    r0, LU.STAT
        tsti  r0, S_ERROR
        bnz   error
        ret

; The flag is over when the shifter is empty, which is in the sample point of its last bit. If that bit was not on the bus, the
; eFPGA sends one more. If our receiver is broken that never comes, so the loop has an end. After it that bit is an error in the
; delimiter, and some of those make us passive.
over:   own   r1, r4                ; 1: a receiver after its error flag. Else 8
        ld    r1, [r1+FIRST]        ; for `six`
        ldi   r4, 8                 ; for `up`
        ld    r0, [BIT]
; The way to this loop decides in which of its 4 instructions the flag ends. At 1 Mbit/s that counts for an error passive node, so a
; change of its length, or of BITS1, has to be measured: see `every_clock` in protocol.py.
going:  ld    isr, LU.STAT
        tsti  isr, S_FLAG
        bz    gone
        djnz  r0, going
gone:   ld    isr, [BITS1]
        sync  isr                   ; around the next sample point
        teste LU.TXE | LU.EV1       ; what the flag left behind
        ret

; An error passive node that is alone on the bus does not go to bus-off, unless somebody moves the bus during its flag. The last word
; from `pump` has PASSIVE set only during the acknowledge slot.
alone:  and   isr, r3
        bz    blame
        call  over
        teste LU.EV0
        bz    silent                ; its flag is always passive
; and `count` returns to the `teste`
; Adds r4 to the error counter of our role, but not below 0. Of what we were doing only the role is left
count:  andi  osr, ROLE
        jmp   up

; The eFPGA sends the first bit of the flag. The other 5 go to the shifter within the bit.
; No `call`: an error has no time for it.
overload: ld  r2, [C_OVERLOAD]
        jmp   flag
error:  ld    r2, [FLAG]            ; always comes from a `bnz`
flag:   st    r2, LU.TXC            ; before C_OFF, which ends the word on its way, and then the eFPGA takes its tags from here
        ld    r0, [C_OFF]
        st    r0, LU.CTRL
        ld    r0, [C_LISTEN]
        st    r0, LU.CTRL
        st    r0, LU.TXD            ; five ones. With the CRC in their place they are zeros, because C_LISTEN clears it
        ldi   r4, 8                 ; for `over`
        tsti  r2, OVERLOAD
        bnz   flagged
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
        ldi   osr, K_SENDER
        bnn   alone
        tsti  isr, S_DOMINANT       ; a recessive stuff bit lost in the arbitration is nobody's fault. Here isr has STAT
        bnz   flagged
blame:  call  count
flagged: jal  r1, settle            ; the frame before an overload flag. And a node that is in bus-off now sends nothing more
        call  over
known:  tsti  r2, PASSIVE           ; of this flag. An overload flag has it never, and the error can be what made us passive
        bz    six
; A passive flag ends after 6 equal bits. RXS has the last bits of the bus. Somebody else can be sending meanwhile, so each look sets the
; deadline again: the first one behind the next sample point counts, and the clock of who sends does not move it away
silent: ld    r0, [BIT]
        ld    isr, LU.RXS           ; the first look is not in the loop: there is no time for a jump
        addi  isr, 1
        andi  isr, 0x3E
        bz    six
same:   sync  r0
        ld    isr, LU.RXS
        addi  isr, 1                ; 6 zeros become 1, and 6 ones become 0
        andi  isr, 0x3E
        bnz   same

; The first bit after the flag. If it is dominant, a receiver was the first to see the error
six:    ld    r2, [P_DELIMITER]
        call  eight                 ; that is the next line, and `up` returns there
; The next deadline is after the 8th bit that follows the flag, and then after every 8th one. For that receiver it is also due at once
eight:  waitt r1
        waitp LU.LINE3, 1, to       ; the last bit of the bus
        bnz   ending                ; from the sample point to the shifter within the bit
        ld    r1, [BITS8]

; Adds r4 to the counter, and goes back to who called `count` or to `eight`
up:     own   r0, osr
        ld    isr, [r0]
        add   isr, r4
        bn    mix
        st    isr, [r0]
; r3 = tag of the error passive state, which a higher counter can only set
mix:    or    r3, isr
        andi  r3, PASSIVE           ; 128, the limit itself
        ld    isr, [C_ZEROS]
        sub   isr, r3               ; the tag in place of the CRC: five ones
        st    isr, [FLAG]
        ret
