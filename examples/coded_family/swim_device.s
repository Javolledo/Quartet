; SWIM, the debug wire of STM8, in low speed (swim.s has the programmer). The device answers the activation and the
; reset with the synchronization frame, and does SRST, ROTF and WOTF on its 128 bytes. Open drain.
.pin   SWIM, uio0
.equ DONE, 0            ; commands finished
.equ SENDS, 3           ; bytes that the command still has
.equ LOW0, 7
.equ LOW1, 8
.equ REST0, 9           ; a bit without its low part
.equ REST1, 10
.equ SAMPLE, 11         ; from the fall to the sample
.equ LEAD, 12           ; before a frame
.equ RESETLOW, 16       ; 128 periods of the SWIM clock
.equ STUCK, 17          ; from the sample on: then the low has lasted more than 64 periods of the SWIM clock
.equ BYTES, 64          ; the memory

; r3 address, r4 count, r6 return of take and value
        hi SWIM
; The entry: four periods and then four of half their length, from rise to rise. UM0470 (3.2) says 1 kHz and 2 kHz, and
; that the device detects the ratio, whatever its clock is. So each period is compared with the one before, within 1/8.
; What is before the activation can look like one period more, so there may be more than four long ones.
; r1 last rise, r2 this period, r6 the one before, in units of 16 clocks. r4: 1 to 4 long ones, 6 to 9 short ones.
        ldi r1, 0
        ldi r4, 0
        ldi r6, 0               ; nothing is like this
period: waitp SWIM, 0
        waitp SWIM, 1
        now r0
        nowh r2
        xor r2, r0
        andi r2, 15
        xor r0, r2
        ror4 r0, r0             ; bits 19 to 4 of the time
        mov r2, r0
        sub r2, r1
        mov r1, r0
near:   mov r3, r6
        shr r3, r3
        shr r3, r3
        shr r3, r3
        mov r0, r6
        sub r0, r2
        add r0, r3
        add r3, r3
        cmp r0, r3              ; 0 to 2/8: from 1/8 shorter to 1/8 longer
        bn good
        cmpi r4, 4
        bnz fresh
        shr r6, r6              ; after four equal ones, the first of half the length
        ldi r4, 5
        jmp near
fresh:  ldi r4, 0               ; this one may be the first of four
good:   mov r6, r2
        cmpi r4, 4
        bz period
        addi r4, 1
        cmpi r4, 9
        bnz period

answer: ld r0, [LEAD]           ; the synchronization frame
        add r0, r0
        sync r0
        lo SWIM, t
        ld r0, [RESETLOW]
        waitt r0
        hi SWIM, t
        waitt r0

command:
        ldi r2, 5               ; header 0, three bits, parity
        jal r6, take
        mov r0, r7
        andi r0, 15
        par r0, r0
        mov r4, r0
        call ack
        or r4, r4
        bnz command
        mov r4, r7
        shr r4, r4
        andi r4, 7              ; 0 SRST, 1 ROTF, 2 WOTF
        bz command
        jal r6, value           ; how many
        st r7, [SENDS]
        jal r6, value           ; the address, of which this memory only needs the end
        jal r6, value
        jal r6, value
        mov r3, r7
        cmpi r4, 2
        bz write
        cmpi r4, 1
        bnz command

read:   andi r3, 127
        mov r0, r3
        addi r0, BYTES
        own r0, r0
        ld r1, [r0]
        par r0, r1
        swap r1, r1
        shr r1, r1
        ldi r2, 0
        ldih r2, 0x80
        or r1, r2               ; header 1
        or r0, r0
        bz even
        ldi r2, 0x40
        or r1, r2
even:   ldi r2, 10
        call send
        ldi r2, 1
        jal r6, take
        tsti r7, 1
        bz read                 ; not acknowledged: the same byte again
        addi r3, 1
        ld r0, [SENDS]
        addi r0, -1
        st r0, [SENDS]
        bnz read
        jmp over

write:  jal r6, value
        andi r3, 127
        mov r0, r3
        addi r0, BYTES
        own r0, r0
        st r7, [r0]
        addi r3, 1
        ld r0, [SENDS]
        addi r0, -1
        st r0, [SENDS]
        bnz write
over:   ld r0, [DONE]
        addi r0, 1
        st r0, [DONE]
        jmp command

; a byte from the programmer into r7. A bad parity is answered with a NACK and the byte is awaited again
value:  st r6, [BYTES-2]        ; send uses r6
retake: ldi r2, 10
        jal r6, take
        par r0, r7              ; with the header, which is 0
        call ack
        par r0, r7
        bnz retake
        shr r7, r7
        andi r7, 0xFF
        ld r6, [BYTES-2]
        jr r6

; r2 bits into r7, which starts at 0. The high between two bits may be 250 ns, so the loop is one piece
take:   ldi r7, 0
tbit:   waitp SWIM, 0
        ld r0, [SAMPLE]
        sync r0
        waitt r0
        in SWIM, msb
        ld r0, [STUCK]
        sync r0
        waitp SWIM, 1, to
        bz stuck
        djnz r2, tbit
        jr r6
stuck:  waitp SWIM, 1           ; a communication reset
        jmp answer

; ack: sends 1 if r0 is 0, else 0
ack:    ldi r2, 1
        ldi r1, 0
        or r0, r0
        bnz nak
        ldih r1, 0x80
nak:    st r5, [BYTES-1]
        call send
        ld r5, [BYTES-1]
        ret

; r2 bits of r1, the highest first. Returns when the last one is released. Between two bits the wire has to be high: a
; programmer can reset the communication while the device talks. A 0 is high for 45 clocks: 11 instructions
send:   ld r0, [LEAD]
        sync r0
        or r1, r1               ; n = the next bit
sbit:   bn one
        ld r6, [LOW0]
        ld r0, [REST0]
low:    tstp SWIM, 1
        bz held
        lo SWIM, t
        waitt r6
        hi SWIM, t
        waitt r0
        add r1, r1
        djnz r2, sbit
        ret
one:    ld r6, [LOW1]
        ld r0, [REST1]
        jmp low
held:   ld r0, [STUCK]
        sync r0
        waitp SWIM, 1, to
        bz stuck
        jmp command
