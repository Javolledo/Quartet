; The branch trace of an AUD port, as the microcontroller sends it: for each address of the ring a command with SYNC
; high that says how many nibbles follow (1, 2, 4 or 8: those that changed since the address before), and the nibbles
; with SYNC low, the lowest first. With nothing to send, idle cycles (3 with SYNC high). The probe reads at each rise of
; CK. A nibble takes 6 instructions, 7 with the one that changes word: 2.5 MHz of CK inside an address. One thread.
.pin D0, uio0
.pin D1, uio1
.pin D2, uio2
.pin D3, uio3
.pin CK, uio4
.pin SYNC, uio5
.equ HEAD, 0            ; host: addresses put in the ring
.equ TAIL, 1            ; thread: addresses sent
.equ LAST_LO, 2
.equ LAST_HI, 3
.equ RING, 64           ; 32 addresses, the low word first

        lo    CK
        hi    SYNC
        hi    D0
        hi    D1
        lo    D2
        lo    D3
loop:   ld    r0, [HEAD]
        ld    r1, [TAIL]
        cmp   r0, r1
        bnz   send
        ldi   r6, 3
        out   D0, x4, clk=CK
        hi    SYNC
        hi    CK
        jmp   loop
send:   mov   r2, r1
        andi  r2, 31
        add   r2, r2
        addi  r2, RING
        own   r2, r2
        ld    r3, [r2]
        addi  r2, 1
        ld    r4, [r2]
        ldi   r6, 11
        ldi   r1, 8
        ld    r0, [LAST_HI]
        cmp   r0, r4
        bnz   go
        ld    r0, [LAST_LO]
        xor   r0, r3
        ldi   r6, 10
        ldi   r1, 4
        ldi   r2, 0
        ldih  r2, 1
        cmp   r0, r2
        bnn   go
        ldi   r6, 9
        ldi   r1, 2
        cmpi  r0, 16
        bnn   go
        ldi   r6, 8
        ldi   r1, 1
go:     out   D0, x4, clk=CK
        hi    SYNC
        hi    CK
        mov   r6, r3
nibble: out   D0, x4, clk=CK
        lo    SYNC
        hi    CK
        cmpi  r1, 5
        bnz   next
        mov   r6, r4                    ; the high word
next:   djnz  r1, nibble
        st    r3, [LAST_LO]
        st    r4, [LAST_HI]
        ld    r0, [TAIL]
        addi  r0, 1
        st    r0, [TAIL]
        jmp   loop
