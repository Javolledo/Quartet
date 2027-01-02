; cJTAG device: what front.v leaves to a program. It looks at the code of each activation, and resets the TAP.
; Data page:
.equ ONLINE, 0              ; activations with the right code
.equ REFUSED, 1             ; and with another one. Then the chip stays offline until the next selection
.equ GOOD, 0x08C            ; OAC 1100, EC 1000, check packet 0000. Bit 0 was the first one
.equ GOOD_TOO, 0x48C        ; the same with the check packet that some controllers send: OAC XOR EC
.equ CTRL_OFF, 0x0B43       ; TXEN, RXEN, ALIGN, 12 bits
.equ CTRL_ON, 0x0BC3        ; with FABEN
.equ OFFLINE, 0x10          ; TXC: tag[0]
.equ SELECTED, 0x20         ; STAT: ev[1]
; The other line unit, which is of the thread that runs jtag_target.s:
.equ SEEN, 0x22D            ; a word of its page: the next EV1 is a reset
.equ TAP_OFF, 0x0041        ; CTRL: TXEN and ALIGN
.equ TAP_ON, 0x00C1
.equ TAP_TXE, 0x10          ; its flag TXE in the high byte of SYS.FLAGS
.equ TAP_TXC, 15
.equ RXF, 2                 ; in the flags that waite gives
.equ EV0, 4
.equ START, 800             ; clocks: that program has started too

        li    r0, CTRL_OFF          ; offline
        st    r0, LU.CTRL
        ldi   r0, 0
        st    r0, [ONLINE]
        st    r0, [REFUSED]
        st    r0, LU.TXC
        ld    r0, LU.RXD
        teste LU.EV0 | LU.RXF
        li    r1, GOOD
        li    r2, GOOD_TOO
        ldi   r3, OFFLINE
        ldi   r4, 0                 ; OFFLINE after a wrong code
        li    r0, START
        sync  r0
        waitt r0
        li    r0, CTRL_ON
        st    r0, LU.CTRL
        jmp   reset

; The TAP gets its first clock three periods of TCKC after the last bit of the code: at 5 MHz, 36 clocks. So a wrong code is
; refused first, and then comes the rest. An escape alone goes through there too, with an old word in RXD. That does no harm
; as long as the program is not late. After a reset it can be late, and so it waits for the selection in another place.
idle:   waite LU.EV0
        call  selected
next:   waite LU.EV0 | LU.RXF, get
        ld    r0, LU.RXD
        cmp   r0, r1
        bz    known
        cmp   r0, r2
        bz    known
        st    r3, LU.TXC            ; offline
        tsti  r7, EV0
        bz    wrong
        call  selected
        bnz   wrong
        st    r4, LU.TXC            ; only a selection, and RXD was an old word
        jmp   next
known:  tsti  r7, EV0
        bz    right
        call  selected
        bnz   right
        st    r4, LU.TXC
        jmp   next
wrong:  cmpi  r4, 0                 ; only the first word after a selection is a code
        bnz   next
        ldi   r4, OFFLINE
        ld    r0, [REFUSED]
        addi  r0, 1
        st    r0, [REFUSED]
        jmp   next
right:  cmpi  r4, 0
        bnz   next
        ld    r0, [ONLINE]
        addi  r0, 1
        st    r0, [ONLINE]
        jmp   next

; After an escape. Comes back if it was a selection, and then the TAP stays as it is. Not z: its code has come too.
selected:
        ldi   r4, 0
        ld    r0, LU.STAT
        tsti  r0, SELECTED
        bz    gone
        tsti  r7, RXF
        ret
gone:   st    r4, LU.TXC
        ld    r0, LU.RXD            ; a code from before is for no one

; Reset or deselection: the TAP goes to Test-Logic-Reset. The other thread has to know it before the TAP starts again.
reset:  ldi   r0, TAP_OFF
        st    r0, LUX.CTRL
        li    r5, SEEN
        st    r3, [r5]
        ldi   r0, 0                 ; a word of one bit, which nobody sees: it only raises TXE
        st    r0, LUX.TXC
        st    r0, LUX.TXD
taken:  ldi   r0, TAP_OFF           ; again: the other thread may write CTRL too
        st    r0, LUX.CTRL
        ld    r0, SYS.FLAGS         ;! old MAIL0 MAIL1 LU.EV1 LUX.RXF LUX.EV0 LUX.EV1: only TAP_TXE (LUX.TXE) is tested
        swap  r0, r0
        tsti  r0, TAP_TXE
        bnz   taken
        ldi   r5, 6                 ; until it waits for EV1
settle: djnz  r5, settle
        ldi   r0, TAP_TXC
        st    r0, LUX.TXC
        ldi   r0, TAP_ON
        st    r0, LUX.CTRL
        jmp   idle
