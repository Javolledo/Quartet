; USB low speed device: transactions, control transfers of chapter 9 and one interrupt endpoint, in one thread.
; usb.v and the line unit do SYNC, NRZI, stuffing and CRC16. A bit lasts 10 instructions of this thread.
; Tokens are not decoded: the only two that this device answers are kept ready, address, endpoint and CRC5 together.
; usb.py fills the constants, the table of requests and the descriptors. The offsets of the page are only here.

.pin DM, uio1                   ; D-, high when idle

; ---- state that a bus reset sets again, copied from INIT (1..8 from 9..16; 1 is copied last)
.equ HALT, 1                    ; endpoint 1: 0 open, 1 halted, negative without a configuration. Last: see `copy`
.equ TOK0, 2                    ; token of endpoint 0 at the present address
.equ NEXT_TOK, 3                ; TOK0 from the end of this control transfer on
.equ CONFIG, 4
.equ PROTOCOL, 5
.equ PID0, 6                    ; SYNC and PID of the next data of endpoint 0
.equ PID1, 7
.equ IDLE, 8                    ; repeat the report after this time, unit 4 ms. 0 never
.equ N_STATE, 8
.equ INIT, 8
; ---- counters and results, read by the host
.equ FRAMES, 21                 ; keep-alives
.equ TAKEN, 22                  ; the REPORT that the USB host acknowledged last. 0: it has to go again
.equ SENT, 23
.equ LAST, 24                   ; FRAMES at that time
.equ LEDS, 25                   ; low byte
.equ BAD, 26                    ; data packets with a wrong PID, CRC, stuffing or size
; ---- a packet: word k has bytes k - 1 and k, so bytes 1 and 2 are the word BUF + 2
.equ BUF, 32                    ; 16 words, aligned to 32
.equ TOKEN, BUF+2
.equ REQUEST, BUF+2
.equ VALUE, BUF+4
.equ INDEX, BUF+6
.equ LENGTH, BUF+8
; ---- constants
.equ RX_OFF, 48
.equ RX_ON, 49
.equ TXC_SYNC, 50
.equ TXC_WORD, 51
.equ TXC_BYTE, 52
.equ TXC_CRC, 53
.equ TXC_EOP, 54
.equ AT_BUF, 27                 ; address of BUF
.equ T_TURN, 28                 ; from the end of a packet to the answer, and longest SE0 that is not a reset
.equ AT_LISTEN, 29              ; return address after a reply
.equ GOOD, 30                   ; CRC register after good data
.equ STEP, 31                   ; r6 after a packet: 4 words more, 8 bytes less
.equ AT_TABLE, 17               ; addresses
.equ AT_TOK_BITS, 18
.equ SET_REPORT, 20             ; r6 while the data of SET_REPORT have not come
.equ W_ACK, 55                  ; SYNC and PID
.equ W_NAK, 56
.equ W_STALL, 57
.equ W_DATA1, INIT+PID0
.equ W_DATA0, INIT+PID1
.equ FLIP, 59                   ; DATA0 <-> DATA1
.equ TOK_EP1, 19                ; what changes in a token from endpoint 0 to 1
.equ TABLE, 60                  ; requests: type and request, value, index, answer. The first is GET_REPORT
.equ REPORT, TABLE+3            ; and its answer is also the report of endpoint 1. The host changes it
.equ N_REQUESTS, 24
.equ N_CONFIGURED, 5            ; the last ones only exist with a configuration
.equ TOK_ZERO, INIT+TOK0

.equ ACK, 0xD2
.equ IN, 0x69
.equ OUT, 0xE1
.equ SETUP, 0x2D
.equ DATA0, 0xC3
.equ DATA1, 0x4B
.equ F_EV0, 4                   ; end of packet

; r4: what the last packet left open. 0, the PID of a token whose data comes next, or PID0 or PID1 if our data waits
; for its ACK. r5: return address
; r6: what is left to send in endpoint 0, page address and bytes << 8. Bit 15: the request is refused

reset:  ldi   r1, N_STATE
copy:   own   r2, r1            ; offset 1 (HALT) is last and negative, so endpoint 0 refuses until the next SETUP
        ld    r6, [r2+INIT]
        st    r6, [r2]
        djnz  r1, copy          ; leaves r1 = 0
        notify 2
        waitp DM, 1
        ld    r2, LU.RXD        ; drop any unread byte from before RUN restart
        jmp   eop               ; reset receiver, drop old flags, clear r4, and jump to alive (r1 = 0)

; ---- a keep-alive, or a reset. After the idle time the report goes again. Marked here and not at its token, because until
; its ACK comes it has to be the same one, also if the host computer already has a new one: 8.6.4
alive:  ld    r3, [FRAMES]
        addi  r3, 1
        st    r3, [FRAMES]
        ld    r2, [IDLE]
        shl   r2, r2
        shl   r2, r2
        bz    listen
        ld    r7, [LAST]
        sub   r3, r7
        cmp   r3, r2
        bn    listen
        st    r1, [TAKEN]       ; 0, and after a reset another value that is no report

; ---- one packet
listen: ld    r1, [AT_BUF]
byte:   waite LU.RXF | LU.EV0, get
        ld    r2, LU.RXD        ; also if the packet was cut: the next byte would count as one lost
        tsti  r7, F_EV0
        bnz   eop
        ld    r3, LU.CRCH       ; save the CRC before a hub can add a bit
        swap  r0, r0
        andi  r0, 0xFF
        swap  r2, r2
        or    r0, r2
        st    r0, [r1]
        addi  r1, 1
        tsti  r1, 16
        bz    byte
        ldi   r3, 0             ; too long. Drain until both lines go low
        djnz  r1, byte

eop:    ld    r7, [T_TURN]
        sync  r7
        ld    r7, [RX_OFF]      ; look for SYNC again. The next packet can start 2 bits after this one
        st    r7, LU.CTRL
        ld    r7, [RX_ON]
        st    r7, LU.CTRL
        ld    r0, [BUF]
        swap  r0, r0
        andi  r0, 0xFF          ; the PID
        waitp DM, 1, to
        bz    reset
        teste LU.RXF | LU.EV0 | LU.EV1, get ;! old LU.EV0 LU.EV1: reset enters eop with r1=0, so bz alive skips any r7 read
        mov   r2, r4
        ldi   r4, 0
        andi  r1, 31            ; bytes
        bz    alive
        tsti  r0, 2
        bnz   other
        cmpi  r1, 3
        bnz   listen
        ld    r1, [TOKEN]
        ld    r7, [TOK0]
        xor   r1, r7
        bz    ep0
        ld    r7, [TOK_EP1]
        cmp   r1, r7
        bnz   listen
        cmpi  r0, IN
        bnz   listen

; ---- IN at endpoint 1
        ld    r7, [HALT]
        or    r7, r7
        bn    listen
        bnz   stall
        ld    r1, [SENT]
        ld    r7, [TAKEN]
        or    r7, r7
        bz    again
        ld    r1, [REPORT]
        cmp   r1, r7
        bz    nak
again:  st    r1, [SENT]
        ldi   r4, PID1
        ld    r0, [PID1]

; ---- send. r0 SYNC and PID, r1 what to send. A handshake if r4 = 0
reply:  ld    r5, [AT_LISTEN]
send:   waitt r7                ; only the wait counts, not the new deadline
        st    r0, LU.TXD
        cmpi  r4, 0
        bz    end
        swap  r2, r1
        andi  r2, 0xFF
        own   r1, r1
        addi  r2, -1            ; bytes left minus one
        bn    crc
word:   ld    r3, [TXC_WORD]    ; z from the byte count
        bnz   full
        ld    r3, [TXC_BYTE]
full:   waite LU.TXE
        st    r3, LU.TXC
        ld    r7, [r1]
        st    r7, LU.TXD
        addi  r1, 1
        tsti  r1, 3             ; end of the four words of a packet
        bz    crc
        addi  r2, -2
        bnn   word
crc:    waite LU.TXE
        ld    r7, [TXC_CRC]
        st    r7, LU.TXC
        st    r7, LU.TXD
end:    waite LU.TXE
        ld    r7, [TXC_EOP]
        st    r7, LU.TXC
        ldi   r7, 0b1100        ; two bits low, J, and one more that the unit does not show
        st    r7, LU.TXD
        ld    r7, [TXC_SYNC]    ; ready for the next packet, when there is less time
        st    r7, LU.TXC
        ret

ep0:    cmpi  r0, IN
        bz    in0
        mov   r4, r0            ; SETUP or OUT
        jmp   listen
in0:    or    r6, r6
        bn    stall             ; with nothing left, the empty packet that ends a transfer
        mov   r1, r6
        ldi   r4, PID0
        ld    r0, [PID0]
        jmp   reply

; ---- ACK of our data. r2 is what was open
other:  cmpi  r0, ACK
        bnz   data
        cmpi  r1, 1
        bnz   listen            ; 8.4.5
        cmpi  r2, PID1
        bz    ack1
        cmpi  r2, PID0
        bnz   listen
        ld    r7, [STEP]
        add   r6, r7
        bnn   more
        ldi   r6, 0
more:   ld    r7, [NEXT_TOK]
        st    r7, [TOK0]
        jmp   flip
ack1:   ld    r7, [SENT]
        st    r7, [TAKEN]
        ld    r7, [FRAMES]
        st    r7, [LAST]
        notify 1
flip:   own   r2, r2
        ld    r7, [r2]
        ld    r3, [FLIP]
        xor   r7, r3
        st    r7, [r2]
        jmp   listen

; ---- DATA0 or DATA1 of the host
data:   tsti  r7, 8             ; seventh one, even if it ended the last byte
        bnz   bad
        ld    r7, [GOOD]
        cmp   r3, r7
        bnz   bad
        cmpi  r2, SETUP
        bz    setup
        cmpi  r2, OUT
        bnz   listen
        cmpi  r0, DATA1
        bnz   old
        or    r6, r6
        bn    stall
        ld    r7, [SET_REPORT]
        cmp   r6, r7
        bnz   ack               ; the status stage, or the same data again
        cmpi  r1, 4
        bnz   ack               ; not one byte
        ldi   r6, 0
        ld    r7, [BUF+2]
        st    r7, [LEDS]
        notify 2
ack:    ld    r0, [W_ACK]
        jmp   reply
nak:    ld    r0, [W_NAK]
        jmp   reply
stall:  ld    r0, [W_STALL]
        jmp   reply

old:    cmpi  r0, DATA0         ; duplicate OUT data get an ACK and no more (8.6)
        bz    ack
bad:    ld    r7, [BAD]
        addi  r7, 1
        st    r7, [BAD]
        jmp   listen

; ---- a request. After the ACK there are 45 bits of time until the next PID has to be read
setup:  cmpi  r0, DATA0
        bnz   bad
        cmpi  r1, 11
        bnz   bad
        ld    r0, [W_ACK]
        call  send
acked:  ld    r7, [TOK0]
        st    r7, [NEXT_TOK]
        ld    r7, [W_DATA1]
        st    r7, [PID0]
        not   r6, r7            ; bit 15 is now 1: refused, unless the table has it
        ld    r0, [VALUE]
        ld    r1, [AT_TABLE]
        ldi   r2, N_REQUESTS - N_CONFIGURED
        ld    r7, [CONFIG]
        cmpi  r7, 0
        bz    find
        addi  r2, N_CONFIGURED
find:   ld    r3, [r1]
        ld    r7, [REQUEST]
        cmp   r3, r7
        bnz   next
        ld    r3, [r1+1]
        cmp   r3, r0
        bz    value
        addi  r3, 1             ; 0xFFFF: any value
        bnz   next
value:  ld    r3, [r1+2]
        ld    r7, [INDEX]
        cmp   r3, r7
        bz    found
next:   addi  r1, 4
        djnz  r2, find
        jmp   listen            ; not in the table: refused

found:  ld    r6, [r1+3]
        swap  r3, r6
        andi  r3, 0xFF
        bz    order
        ld    r7, [LENGTH]
        cmp   r7, r3
        bnn   listen
        andi  r6, 0xFF          ; the host asked for less
        swap  r7, r7
        or    r6, r7
        jmp   listen
order:  own   r1, r6            ; without data for the host, the answer is the address of some code
        jr    r1                ; the high byte of r6 is already zero for the status packet

set_address:
        ld    r3, [TOK_ZERO]
        ld    r1, [AT_TOK_BITS]
bit:    tsti  r0, 1
        bz    zero
        ld    r7, [r1]
        xor   r3, r7
zero:   addi  r1, 1
        shr   r0, r0
        bnz   bit
        st    r3, [NEXT_TOK]
        jmp   listen
set_config:
        st    r0, [CONFIG]
        notify 2
        addi  r0, -1            ; 1 opens the endpoint, 0 takes it out
clear_halt:                     ; here the value of the request is 0
        ld    r7, [W_DATA0]
        st    r7, [PID1]
halt:   st    r0, [HALT]
        jmp   listen
set_halt:
        addi  r0, 1
        jmp   halt
set_idle:
        swap  r0, r0
        st    r0, [IDLE]
        jmp   listen
set_protocol:
        st    r0, [PROTOCOL]
        jmp   listen
