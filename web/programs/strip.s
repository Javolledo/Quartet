; SPDX-License-Identifier: Apache-2.0
; A strip of 8 colour LEDs (WS2812B). One wire: a short pulse
; is a 0, a long one is a 1. The eFPGA of the line unit makes
; the pulses (see its Verilog). This program gives it bytes.

.equ BYTES, 24          ; 8 LEDs: green, red and blue of each
; How far the picture turns. Write 21: the other way round
.equ STEP, 3
.equ TIMES, 8           ; the same picture before it turns
.equ PAUSE, 21000       ; 350 us of silence show the picture

        ldi   r4, 0             ; where the picture starts
turn:   ldi   r3, TIMES
picture:
        li    r0, PAUSE
        sync  r0                ; deadline: now + PAUSE
        waitt r0

        ldi   r2, BYTES
        mov   r1, r4
byte:   own   r0, r1            ; address of this byte
        ld    r0, [r0]
        st    r0, LU.TXD
        waite LU.TXE            ; there is room for the next
        addi  r1, 1
        cmpi  r1, BYTES
        bn    more
        ldi   r1, 0
more:   djnz  r2, byte

        djnz  r3, picture
        addi  r4, STEP
        cmpi  r4, BYTES
        bn    turn
        addi  r4, 0 - BYTES
        jmp   turn

; The picture: green, red, blue
.data 0, 0x00
.data 1, 0xFF
.data 2, 0x00
.data 3, 0x50
.data 4, 0xFF
.data 5, 0x00
.data 6, 0xC0
.data 7, 0xE0
.data 8, 0x00
.data 9, 0xE0
.data 10, 0x20
.data 11, 0x00
.data 12, 0xC0
.data 13, 0x00
.data 14, 0xA0
.data 15, 0x40
.data 16, 0x00
.data 17, 0xFF
.data 18, 0x00
.data 19, 0x70
.data 20, 0xFF
.data 21, 0x00
.data 22, 0xFF
.data 23, 0x80
