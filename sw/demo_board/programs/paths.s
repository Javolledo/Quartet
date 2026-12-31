; What a thread reaches and the host wrote, or the other way round: data memory, program memory and the line
; units. Runs in thread 3, so LU is line unit 1 and LUX line unit 0.
.equ N_DATA, 22
.equ N_JUMP, 11
        ldi   r0, 16
        own   r0, r0              ; the addresses to try, words 16 and on
        ldi   r4, 64
        own   r4, r4              ; results
        ldi   r1, N_DATA
data:   ld    r2, [r0]
        ld    r3, [r2]            ; what the host wrote there
        st    r3, [r4]
        not   r3, r3
        st    r3, [r2]            ; and back, inverted, for the host
        addi  r0, 1
        addi  r4, 1
        djnz  r1, data
        ldi   r0, 40
        own   r0, r0              ; the addresses of the program memory to jump to
        ldi   r2, N_JUMP
jumps:  ld    r1, [r0]
        ldi   r3, 0
        call  go
        st    r3, [r4]            ; each target leaves its own number
        addi  r0, 1
        addi  r4, 1
        djnz  r2, jumps
        li    r1, 0x1357
        st    r1, LU.SEEDL
        li    r1, 0x2468
        st    r1, LU.SEEDH
        st    r1, LU.CRCL         ; any value: it loads the seed
        li    r1, 0xBABE
        st    r1, LUX.SEEDL
        li    r1, 0xCAFE
        st    r1, LUX.SEEDH
        st    r1, LUX.CRCL
        ld    r1, LU.CRCL
        st    r1, [r4+0]
        ld    r1, LU.CRCH
        st    r1, [r4+1]
        ld    r1, LUX.CRCL
        st    r1, [r4+2]
        ld    r1, LUX.CRCH
        st    r1, [r4+3]
        notify 1
end:    jmp   end
go:     jr    r1
