; NEC infrared remote transmitter (Cluster 1, Group 1 [SLOT], Thread 2 + LU1 with nec_tx.v).
; Drives Linux gpio-ir-recv (active low, open drain) with standard 32-bit NEC frames and repeat frames.
; Exact 562.5 us unit via DIV = 2250 clocks (37.5 us) and /15 counter in nec_tx.v.

.equ GO,          0             ; host: increment to transmit a frame
.equ DONE,        1             ; thread: mirrors GO when frame completes
.equ ADDR,        2             ; host: 16-bit NEC address word ({~addr, addr} or {addr_hi, addr_lo})
.equ CMD,         3             ; host: 16-bit NEC command word ({~cmd, cmd})
.equ REPEAT,      4             ; host: 0 = full 32-bit frame, 1 = NEC repeat frame
.equ COUNT,       5             ; thread: frames transmitted

.equ CTRL_ON,     0x0081        ; FABEN | TXEN (LSB first)
.equ TXC_HDR,     0x040F        ; 16 units, tag=0, MORE (9.000 ms low)
.equ TXC_HSPC,    0x0407        ; 8 units,  tag=0, MORE (4.500 ms high)
.equ TXC_RSPC,    0x0403        ; 4 units,  tag=0, MORE (2.250 ms high)
.equ TXC_DATA,    0x041F        ; 16 bits,  tag=1, MORE (NEC pulse-distance bits)
.equ TXC_TRAIL,   0x0000        ; 1 unit,   tag=0       (562.5 us low, then releases high)

        li r1, CTRL_ON
        st r1, LU.CTRL
        ldi r4, 0
        st r4, [DONE]
        st r4, [COUNT]

loop:   ld r0, [GO]
        cmp r0, r4
        bz loop
        mov r4, r0
        ld r1, [ADDR]
        ld r2, [CMD]
        ld r3, [REPEAT]

        teste LU.TXE
        li r0, TXC_HDR
        st r0, LU.TXC
        ldi r0, 0
        st r0, LU.TXD               ; 9.000 ms header pulse
        waite LU.TXE
        cmpi r3, 0
        bnz repeat_frame

        li r0, TXC_HSPC
        st r0, LU.TXC
        li r0, 0xFFFF
        st r0, LU.TXD               ; 4.500 ms header space
        waite LU.TXE
        li r0, TXC_DATA
        st r0, LU.TXC
        st r1, LU.TXD               ; 16 address bits
        waite LU.TXE
        st r2, LU.TXD               ; 16 command bits
        jmp trailer

repeat_frame:
        li r0, TXC_RSPC
        st r0, LU.TXC
        li r0, 0xFFFF
        st r0, LU.TXD               ; 2.250 ms repeat space

trailer:
        waite LU.TXE
        ldi r0, TXC_TRAIL
        st r0, LU.TXC
        ldi r0, 0
        st r0, LU.TXD               ; 562.5 us trailer pulse
busy:   ld r0, LU.STAT
        tsti r0, 1
        bnz busy

        ld r0, [COUNT]
        addi r0, 1
        st r0, [COUNT]
        st r4, [DONE]
        notify 1
        jmp loop
