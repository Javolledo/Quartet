; SPDX-License-Identifier: Apache-2.0
; A UART that answers: every character that arrives goes back.
; The eFPGA of the line unit finds the bits (see its Verilog).
; This program only sees whole characters.

; Write 1 here, press Load, and type HAL:
.equ ADD, 0

loop:   waite LU.RXF    ; wait for 8 bits and the stop bit
        ld    r0, LU.RXD
        addi  r0, ADD
        ldih  r0, 1     ; bit 8: the stop bit of the answer
        shl   r0, r0    ; a 0 comes in below: its start bit
        st    r0, LU.TXD
        jmp   loop
