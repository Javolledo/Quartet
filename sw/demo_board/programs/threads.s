; Every instruction that needs no wire, the same words in every thread. Word k of the results is word 64 + k of
; the page of the thread. After a store, ";=" gives the value that it has to leave and "+t" adds thread x 0x100;
; build.py takes the table of the self-test from these lines.
.data 16, 0x1234
.data 17, 0xBEEF
        ldi   r0, 0x40
        own   r0, r0              ; r0 = word 64 of my page
        st    r0, [r0+0]          ;= 0x0040 +t own
        now   r1
        nowh  r2
        st    r1, [r0+62]         ; read by the self-test as it is
        st    r2, [r0+63]

        ldi   r1, 0xA5
        st    r1, [r0+1]          ;= 0x00A5 ldi
        ldih  r1, 0x3C
        st    r1, [r0+2]          ;= 0x3CA5 ldih
        addi  r1, -128
        st    r1, [r0+3]          ;= 0x3C25 addi
        ldi   r1, 0xA5
        ldih  r1, 0x3C
        andi  r1, 0x0F
        st    r1, [r0+4]          ;= 0x0005 andi
        li    r1, 0x7FFF
        ldi   r2, 1
        add   r1, r2
        st    r1, [r0+5]          ;= 0x8000 add
        ldi   r1, 3
        ldi   r2, 5
        sub   r1, r2
        st    r1, [r0+6]          ;= 0xFFFE sub
        li    r1, 0xF0F0
        li    r2, 0x3CA5
        mov   r4, r1
        and   r4, r2
        st    r4, [r0+7]          ;= 0x30A0 and
        mov   r4, r1
        or    r4, r2
        st    r4, [r0+8]          ;= 0xFCF5 or
        mov   r4, r1
        xor   r4, r2
        st    r4, [r0+9]          ;= 0xCC55 xor
        not   r4, r2
        st    r4, [r0+10]         ;= 0xC35A not
        li    r1, 0x8001
        shl   r4, r1
        st    r4, [r0+11]         ;= 0x0002 shl
        shr   r4, r1
        st    r4, [r0+12]         ;= 0x4000 shr
        mov   r4, r2
        st    r4, [r0+13]         ;= 0x3CA5 mov
        swap  r4, r2
        st    r4, [r0+14]         ;= 0xA53C swap
        par   r4, r2
        st    r4, [r0+15]         ;= 0x0000 par-even
        ldi   r4, 7
        par   r4, r4
        st    r4, [r0+16]         ;= 0x0001 par-odd
        ror4  r4, r2
        st    r4, [r0+17]         ;= 0x53CA ror4
        li    r4, 0x12AB
        own   r4, r4
        st    r4, [r0+18]         ;= 0x00AB +t own-low-byte

        now   r1
        nop
        now   r2
        sub   r2, r1
        st    r2, [r0+19]         ;= 0x0008 nop
        now   r1
        ld    r2, SYS.TIMEL
        sub   r2, r1
        st    r2, [r0+20]         ;= 0x0004 ld-SYS.TIMEL
        ld    r2, SYS.RUN
        st    r2, [r0+21]         ;= 0x000F ld-SYS.RUN

        ld    r1, [16]
        st    r1, [r0+22]         ;= 0x1234 ld-page
        ldi   r4, 0x0F
        own   r4, r4
        ld    r2, [r4+2]
        st    r2, [r0+23]         ;= 0xBEEF ld-register-offset
        st    r1, [20]
        ld    r2, [20]
        st    r2, [r0+24]         ;= 0x1234 st-page
        st    r0, PAIR.3          ; the self-test looks for it in the page of the partner
        ld    r2, PAIR.3
        st    r2, [r0+25]         ;= 0x0040 +t ld-PAIR

        notify 1
end:    jmp   end
