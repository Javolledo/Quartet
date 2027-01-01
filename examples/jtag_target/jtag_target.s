; JTAG target: what the TAP of jtag_target.v leaves to a program. It decodes the instruction, puts the register that it
; selects in the CRC register, and gives the host what Update brings.
;
; The page is a table of 16 rows of 16 words. Columns 0 to 11 of a row describe one instruction:
.equ SEEDH, 0               ; what Capture loads: bits 0 to 15 of the register, bit 0 on top
.equ SEEDL, 1               ; and bits 16 to 31. A register of n bits has zeros after them
.equ POLYH, 2               ; 1 << (32 - n)
.equ POLYL, 3
.equ CODE, 4                ; the instruction as CRCH and CRCL give it, its bit 0 on top
.equ CODEL, 5
.equ OTHER, 6               ; row of another instruction with the same four low bits, or that of BYPASS
.equ KIND, 7                ; address of its part of this program. The instruction before that one is the way in
.equ AFTER, 8               ; number of the update, written after the value
.equ VALUEH, 9              ; for the host: the value of the last Update
.equ VALUEL, 10
.equ BEFORE, 11             ; number of the update, written before the value: if both are equal the value is whole
; The low four bits of an instruction choose the row. Columns 12 to 15 of the first rows have the variables:
.equ NEWH, 12               ; the host asks for a new value: bits 0 to 15,
.equ NEWL, 13               ; 16 to 31,
.equ NEWPTR, 14             ; where bits n - 32 to n - 1 of the long register are,
.equ REQUEST, 15            ; and the row plus 1, written last. The thread writes 0 when it is done
.equ BYPASS, 28             ; row of BYPASS
.equ LATE, 29               ; times that two events came together that should not: TCK is too fast
.equ PTR, 30                ; bits n - 32 to n - 1 of the long register, as the next Capture will take them,
.equ LIVE, 31               ; and as the transmitter has them
.equ SHOWN, 44              ; mailbox: flags that the last Capture could see. 0x8000 there is room, 0x4000 there is a word
.equ TRST, 45               ; not 0: the next EV1 is a reset and not an Update
.equ MUTE, 46               ; CTRL for the long register: receiver on, transmitter off,
.equ HEAR, 47               ; and both on
.equ IN_HEAD, 60            ; pointers of the two rings. They count words and do not wrap at the size
.equ IN_TAIL, 61
.equ OUT_HEAD, 62
.equ OUT_TAIL, 63
; The page of the partner: PAIR.8 to 13 is what an Update of the long register gives, and then its buffers and the rings.
.equ RINGS, 64              ; 32 words in, 32 words out
.equ PARTNER, 1             ; number of the page of the partner

.equ ID_ROW, 0x10           ; row after Test-Logic-Reset
.equ LONG_IR, 0             ; 1: the instruction has more than 16 bits
.equ IR_POLY, 0x1000        ; the half of the polynomial of the instruction that is not 0

.equ OFF, 0x0041            ; CTRL: TXEN and ALIGN, the eFPGA is off
.equ ON, 0x00C1             ; with the eFPGA
.equ TXE, 1
.equ RXF, 2
.equ EV0, 4                 ; Select-IR or Exit1-IR
.equ EV1, 8                 ; Update-DR, Update-IR or Test-Logic-Reset

; r0 row of the instruction, r3 number of updates, r4 zero, r5 0x8000, r6 IR_POLY, r7 flags and scratch, r1 r2 scratch.
; With a slow TCK nothing here matters. With the fastest one, an event must not wait for more than about eleven
; instructions, and that is why there are so many looks at the flags. The thread knows which event it is from where it
; waits for it: after Exit1-IR, for example, EV1 cannot be anything but Update-IR.

        li    r1, OFF - 1           ; without TXEN. The TAP goes to Test-Logic-Reset, whatever it was doing
        st    r1, LU.CTRL
        ldi   r4, 0
        li    r5, 0x8000
        li    r6, IR_POLY
        ldi   r0, 0                 ; an update that was cut when the thread was stopped
        own   r0, r0
        ldi   r3, 16
clear:  st    r4, [r0+BEFORE]
        st    r4, [r0+AFTER]
        addi  r0, 16
        djnz  r3, clear
        st    r4, [REQUEST]
        ld    r1, LU.RXD
        teste LU.TXE | LU.RXF | LU.EV0 | LU.EV1
        li    r1, ON
        st    r1, LU.CTRL
trst:   waite LU.EV1                ; TRST: the other thread has turned the eFPGA off, and turns it on
reset:  ldi   r4, 0
        st    r4, [TRST]
        ldi   r0, ID_ROW
        own   r0, r0
        jmp   load

; Exit1-IR and the next event at once: the thread is late, and nobody knows what was lost.
late:   ld    r1, [LATE]
        addi  r1, 1
        st    r1, [LATE]
        ld    r0, [BYPASS]
load:   ld    r1, [r0+SEEDH]
        ld    r2, [r0+SEEDL]
        st    r1, LU.SEEDH
        st    r2, LU.SEEDL
        jmp   commit

; Select-IR: 2.5 clocks of TCK until the first bit has to be out, 3 until the first one comes in.
select: st    r5, LU.SEEDH          ; Capture-IR gives 1
        st    r4, LU.SEEDL
        st    r4, LU.CRCL           ; any write loads the seed
poly:   st    r6, LU.POLYH
        st    r4, LU.POLYL
        jmp   exit
select_long:
        st    r5, LU.SEEDH
        st    r4, LU.SEEDL
        st    r4, LU.CRCL
long_poly:
        st    r4, LU.POLYH
        st    r6, LU.POLYL
exit:   waite LU.EV0 | LU.EV1 | LU.TXE, get
        cmpi  r7, EV1
        bz    reset                 ; there was no Exit1-IR
        cmpi  r7, EV0
        bz    decode
        tsti  r7, TXE
        bnz   trst
        jmp   late

; Exit1-IR: 4.5 clocks until the first bit of the data register. The instruction counts at Update-IR, but it can be
; looked up now. After a pause more bits can come, and then another Exit1-IR.
decode: ld    r1, LU.CRCH
        swap  r0, r1
        andi  r0, 0xF0
        own   r0, r0
look:   ld    r2, [r0+CODE]
        cmp   r2, r1
        bz    found + LONG_IR * (half - found)
other:  ld    r0, [r0+OTHER]
        ld    r2, [BYPASS]
        cmp   r0, r2
        bnz   look
found:  ld    r1, [r0+SEEDH]
        ld    r2, [r0+SEEDL]
        st    r1, LU.SEEDH
        st    r2, LU.SEEDL
        waite LU.EV0 | LU.EV1 | LU.TXE, get
        cmpi  r7, EV1
        bnz   not_yet
commit: st    r4, LU.CRCL
        ld    r1, [r0+POLYH]
        st    r1, LU.POLYH
        ld    r1, [r0+POLYL]
        st    r1, LU.POLYL
        st    r4, [SHOWN]
enter:  ld    r1, [r0+KIND]
        addi  r1, -1
        jr    r1
half:   ld    r2, LU.CRCL
        ld    r7, [r0+CODEL]
        cmp   r2, r7
        bz    found
        jmp   other
not_yet:
        cmpi  r7, EV0
        bz    decode
        tsti  r7, TXE
        bnz   trst
        jmp   select + LONG_IR * (select_long - select)     ; Update-IR, and Select-IR at once

; A data register is selected.
idle:   teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        ld    r1, [REQUEST]
        addi  r1, -1
        bnn   serve
        jmp   idle
event:  cmpi  r7, EV0
        bz    select + LONG_IR * (select_long - select)
        cmpi  r7, EV1
        bnz   odd
        ld    r1, LU.CRCH           ; Update-DR: 3.5 clocks until the first bit of the next scan
        ld    r2, LU.CRCL
        ld    r7, [r0+KIND]
        jr    r7
odd:    tsti  r7, TXE
        bnz   trst
        jmp   reset                 ; Select-IR and one clock later Test-Logic-Reset

        jmp   idle
plain:  st    r4, LU.CRCL           ; the next Capture gives the value of the host
        jmp   publish

        jmp   idle
keep:   st    r1, [r0+SEEDH]        ; the next Capture gives this value, which is still in the CRC register
        st    r2, [r0+SEEDL]
publish:
        addi  r3, 1
        st    r3, [r0+BEFORE]
        st    r1, [r0+VALUEH]
        st    r2, [r0+VALUEL]
        st    r3, [r0+AFTER]
        notify 1
        jmp   idle

        jmp   idle
constant:
        st    r4, LU.CRCL
        jmp   idle

; A new value of the host, for any row. An event in the middle goes first, and then this starts again. The row changes
; between two looks at the flags, and the seed too, so nobody sees half a value. This has the tightest time of all: the
; TAP can go on to Select-IR at any point, and then there are 2.5 clocks of TCK until the first bit has to be out.
serve:  tstp  LU.LINE3, 1           ; never in a scan: its Update would have to wait
        bz    idle                  ; also from the mailbox, which waits then
        ld    r1, [NEWH]
        ld    r2, [NEWL]
        teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        ld    r4, [REQUEST]
        addi  r4, -1
        st    r1, [r4+SEEDH]
        st    r2, [r4+SEEDL]
        ld    r7, [NEWPTR]
        st    r7, [PTR]
        cmp   r4, r0
        ldi   r4, 0
        bnz   unseen
        teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        tstp  LU.LINE3, 1
        bz    idle
        st    r1, LU.SEEDH
        st    r2, LU.SEEDL
        st    r4, LU.CRCL           ; if Capture-DR came now, the first bit has to be out 1.5 clocks of TCK later
        st    r4, [REQUEST]
        jmp   idle
unseen: teste LU.EV0 | LU.EV1 | LU.TXE, get
        bnz   event
        st    r4, [REQUEST]
        jmp   enter
