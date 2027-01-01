; SWD host (ADIv5.2) with line reset, JTAG-to-SWD switch, DP/AP transfers, WAIT/FAULT/parity.
; Data page:
;   [0] OP (0 = raw host sequence, 1 = SWD transfer)
;   [1] FLAGS (bit 0: set DIV/MID, bit 1: overrun, bit 2: read, bits 5:4: turn-1)
;   [2] DIV   [3] MID
;   OP=0: [4] COUNT, [8..] pairs of (TXC, DATA)
;   OP=1: [4] REQ, [5] WLO, [6] WHI, [7] WPAR
;         outputs: [8] ACK, [9] RLO, [10] RHI, [11] PARITY_OK

.equ CTRL_BASE, 0x0083     ; TXEN | RXEN | FABEN (LSB first)
.equ TAG_RX, 0x00          ; target drives, capture RX
.equ TAG_TX, 0x10          ; host drives, no RX
.equ TAG_TRN, 0x20         ; turnaround (released, no RX)
.equ FLAG_SET_DIV, 1
.equ FLAG_OVERRUN, 2
.equ FLAG_READ, 4
.equ REQ_XOR, 0            ; nonzero only for negative control

main:   waite MAIL0
        ld    r2, [1]
        tsti  r2, FLAG_SET_DIV
        bz    nodiv
div_w:  ld    r0, LU.STAT  ; DIV restarts bit timers: wait until transmitter is idle
        tsti  r0, 1
        bnz   div_w
        ld    r0, [2]
        st    r0, LU.DIV
        ld    r1, [3]
        st    r1, LU.MID
nodiv:  ld    r0, [0]
        cmpi  r0, 0
        bnz   xfer

; OP=0: raw host-driven sequence (line reset, JTAG-to-SWD switch)
        ld    r4, [4]
        cmpi  r4, 0
        bz    done
        ldi   r0, 8
        own   r0, r0
raw_lp: ld    r1, [r0]
        ld    r2, [r0+1]
        call  send_w
        addi  r0, 2
        djnz  r4, raw_lp
        jmp   done

; OP=1: full SWD transaction
xfer:   ; 1. Send 8-bit request header
        ldi   r1, 7 | TAG_TX
        ld    r2, [4]
        li    r3, REQ_XOR
        xor   r2, r3
        call  send_w

        ; 2. First turnaround (1..4 clocks)
        call  do_turn

        ; 3. Receive 3-bit ACK
        ldi   r1, 2 | TAG_RX
        call  recv_w
        st    r3, [8]      ; save ACK
        ldi   r0, 0
        st    r0, [9]
        st    r0, [10]
        ldi   r0, 1
        st    r0, [11]     ; default parity_ok = 1

        ; Check if ACK is valid (OK=1, WAIT=2, FAULT=4)
        mov   r4, r3       ; r4 = ACK
        cmpi  r4, 1
        bz    ack_valid
        cmpi  r4, 2
        bz    ack_valid
        cmpi  r4, 4
        bz    ack_valid

        ; Reserved/no ACK: clock 33 + turn released cycles and finish
        ldi   r1, 15 | TAG_TRN
        ldi   r2, 0
        call  send_w
        ldi   r1, 15 | TAG_TRN
        call  send_w
        ldi   r1, 0 | TAG_TRN
        call  send_w
        call  do_turn
        jmp   done

ack_valid:
        ld    r0, [1]
        tsti  r0, FLAG_READ
        bz    do_write

; --- Read transaction ---
        cmpi  r4, 1
        bz    rd_ok
        tsti  r0, FLAG_OVERRUN
        bz    rd_trn
        ; Overrun mode WAIT/FAULT read: 33 released clocks
        ldi   r1, 15 | TAG_TRN
        ldi   r2, 0
        call  send_w
        ldi   r1, 15 | TAG_TRN
        call  send_w
        ldi   r1, 0 | TAG_TRN
        call  send_w
        jmp   rd_trn

rd_ok:  ldi   r1, 15 | TAG_RX
        call  recv_w
        st    r3, [9]      ; RLO
        mov   r4, r3       ; accumulate XOR for parity
        ldi   r1, 15 | TAG_RX
        call  recv_w
        st    r3, [10]     ; RHI
        xor   r4, r3
        par   r4, r4       ; expected even parity bit
        ldi   r1, 0 | TAG_RX
        call  recv_w       ; r3 = received parity bit
        xor   r4, r3
        ldi   r3, 1
        xor   r4, r3       ; 1 if match, 0 if mismatch
        st    r4, [11]

rd_trn: call  do_turn
        jmp   idle8

; --- Write transaction ---
do_write:
        call  do_turn
        cmpi  r4, 1
        bz    wr_data
        ld    r0, [1]
        tsti  r0, FLAG_OVERRUN
        bz    idle8
wr_data:
        ldi   r1, 15 | TAG_TX
        ld    r2, [5]      ; WLO
        call  send_w
        ldi   r1, 15 | TAG_TX
        ld    r2, [6]      ; WHI
        call  send_w
        ldi   r1, 0 | TAG_TX
        ld    r2, [7]      ; WPAR
        call  send_w

idle8:  ldi   r1, 7 | TAG_TX
        ldi   r2, 0
        call  send_w

done:   notify 1
        jmp   main

; --- Subroutines (r5 = link register) ---
; do_turn: clock (turn) released cycles using FLAGS[5:4] = turn - 1
do_turn:
        ld    r1, [1]
        shr   r1, r1
        shr   r1, r1
        shr   r1, r1
        shr   r1, r1
        andi  r1, 3
        li    r2, TAG_TRN
        or    r1, r2
        ldi   r2, 0
        ; fall through to send_w

; send_w: send word r2 with TXC = r1 (TAG_TX or TAG_TRN, no RX)
send_w: teste LU.TXE
        st    r1, LU.TXC
        st    r2, LU.TXD
        waite LU.TXE
swait:  ld    r3, LU.STAT
        tsti  r3, 1
        bnz   swait
        ret

; recv_w: receive word with TXC = r1 (TAG_RX) into r3
recv_w: mov   r3, r1
        andi  r3, 0x0F
        swap  r3, r3
        li    r2, CTRL_BASE
        or    r3, r2
        st    r3, LU.CTRL
        st    r1, LU.TXC
        ldi   r2, 0
        st    r2, LU.TXD
        waite LU.RXF
        ld    r3, LU.RXD
        ret
