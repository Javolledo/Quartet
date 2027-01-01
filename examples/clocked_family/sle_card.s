; A memory card SLE4442 with RST, CLK and I/O (open drain, released when high). One thread, no line unit. The clock
; of the reader is 50 kHz at most, 1,200 clocks of the chip, so a loop over the pins is fast enough.
;
; Main memory: 256 bytes in words 64 to 191 of the page, the byte with the even address low. Protection memory: words
; 0 and 1, a 0 protects the byte of the same number. Security memory: the error counter and the three bytes of
; the code. The code is compared byte by byte after one bit of the counter was cleared.
.pin RST, uio0
.pin CLK, uio1
.pin IO, uio2

.equ PROT, 0
.equ EC, 2
.equ PSC1, 3            ; PSC1, PSC2, PSC3 in 3 to 5
.equ PASSED, 6          ; bits 0 to 2: that byte of the code was right; bit 3: a bit of EC was cleared
.equ BUSY, 7            ; clocks of the internal processing
.equ OUT, 8             ; two words: the security memory as it is read
.equ MEM, 64            ; main memory

        hi    IO
main:   tstp  RST, 1
        bnz   reset
        tstp  CLK, 1
        bz    main
        tstp  IO, 1
        bz    main                      ; clock high and I/O high
high:   tstp  RST, 1
        bnz   reset
        tstp  CLK, 1
        bz    main
        tstp  IO, 0
        bz    high

; ------------------------------------------------------------------ START: 24 bits, LSB first, and STOP
        ldi   r4, 16
first:  call  rise
        in    IO
        djnz  r4, first
        mov   r3, r7                    ; control byte low, address high
        ldi   r4, 8
second: call  rise
        in    IO
        djnz  r4, second
        call  rise
        waitp IO, 1
        call  fall                      ; what the card does begins here

        swap  r0, r7                    ; the data byte
        andi  r0, 0xFF
        swap  r2, r3                    ; the address
        andi  r2, 0xFF
        andi  r3, 0xFF
        cmpi  r3, 0x30
        bz    rmain
        cmpi  r3, 0x31
        bz    rsec
        cmpi  r3, 0x34
        bz    rprot
        cmpi  r3, 0x33
        bz    compare
        cmpi  r3, 0x39
        bz    wsec
        ld    r1, [PASSED]
        andi  r1, 7
        cmpi  r1, 7
        bnz   busy                      ; not verified: processing, and nothing changes
        cmpi  r3, 0x38
        bz    wmain
        cmpi  r3, 0x3C
        bz    wprot
        jmp   main

; ------------------------------------------------------------------ what is read
rmain:  li    r4, 256
        sub   r4, r2
        addi  r2, 127                   ; byte 128 of the page is byte 0 of the memory
        addi  r2, 1
        jmp   send
rprot:  li    r2, 2 * PROT
        ldi   r4, 4
        jmp   send
rsec:   ld    r0, [EC]
        ld    r3, [PASSED]
        andi  r3, 7
        cmpi  r3, 7
        bnz   hidden
        ld    r1, [PSC1]
        swap  r1, r1
        or    r0, r1
        st    r0, [OUT]
        ld    r0, [PSC1+1]
        ld    r1, [PSC1+2]
        swap  r1, r1
        or    r0, r1
        st    r0, [OUT+1]
        jmp   secret
hidden: st    r0, [OUT]
        ldi   r0, 0
        st    r0, [OUT+1]
secret: li    r2, 2 * OUT
        ldi   r4, 4
        jmp   send

; ATR: the first four bytes of the main memory, the first bit as RST falls
reset:  ldi   r4, 0                     ; pulses of CLK while RST is high
pulse:  tstp  RST, 0
        bnz   ended
        tstp  CLK, 1
        bz    pulse
        ldi   r4, 1
        jmp   pulse
ended:  hi    IO
        cmpi  r4, 0
        bz    main                      ; RST without CLK: an interrupt
        ldi   r2, 2 * MEM
        ldi   r4, 4

; r4 bytes from byte address r2 of the page. The first bit now, the next ones at each fall, then I/O is free.
send:   mov   r1, r2
        shr   r1, r1
        own   r1, r1
        ld    r6, [r1]
        tsti  r2, 1
        bz    even
        swap  r6, r6
even:   ldi   r3, 8
bit:    out   IO
        call  fall
        djnz  r3, bit
        addi  r2, 1
        djnz  r4, send
        hi    IO
        jmp   main

; ------------------------------------------------------------------ what is written
compare:
        ld    r1, [PASSED]
        tsti  r1, 8
        bz    busy                      ; no bit of the counter was cleared
        cmpi  r2, 1
        bz    byte1
        cmpi  r2, 2
        bz    byte2
        cmpi  r2, 3
        bnz   busy
        ld    r3, [PSC1+2]
        ldi   r4, 4
        jmp   check
byte1:  ld    r3, [PSC1]
        ldi   r4, 1
        jmp   check
byte2:  ld    r3, [PSC1+1]
        ldi   r4, 2
check:  cmp   r3, r0
        bnz   busy
        or    r1, r4
        st    r1, [PASSED]
        jmp   busy

wsec:   ld    r1, [PASSED]
        andi  r1, 7
        cmpi  r1, 7
        bz    open
        cmpi  r2, 0
        bnz   busy
        ld    r1, [EC]                  ; not verified: bits of the counter can only be cleared
        and   r0, r1
        st    r0, [EC]
        ld    r1, [PASSED]
        ldi   r2, 8
        or    r1, r2
        st    r1, [PASSED]
        jmp   busy
open:   cmpi  r2, 0
        bnz   code
        andi  r0, 7
        st    r0, [EC]
        jmp   busy
code:   cmpi  r2, 4
        bnn   busy                      ; addresses 1 to 3
        own   r1, r2
        addi  r1, EC
        st    r0, [r1]
        jmp   busy

wmain:  cmpi  r2, 32
        bnn   write
        call  protbit                   ; r6 = the word, r4 = the bit
        and   r6, r4
        bz    busy
write:  mov   r1, r2
        shr   r1, r1
        addi  r1, MEM
        own   r1, r1
        ld    r6, [r1]
        tsti  r2, 1
        bz    low
        andi  r6, 0xFF                  ; odd address: the high byte
        swap  r0, r0
        or    r6, r0
        st    r6, [r1]
        jmp   busy
low:    swap  r6, r6
        andi  r6, 0xFF
        swap  r6, r6
        or    r6, r0
        st    r6, [r1]
        jmp   busy

wprot:  cmpi  r2, 32
        bnn   busy
        mov   r1, r2                    ; only if the data byte is the one in the memory
        shr   r1, r1
        addi  r1, MEM
        own   r1, r1
        ld    r6, [r1]
        tsti  r2, 1
        bz    same
        swap  r6, r6
same:   andi  r6, 0xFF
        cmp   r6, r0
        bnz   busy
        call  protbit
        not   r4, r4
        and   r6, r4
        st    r6, [r1]

; ------------------------------------------------------------------ processing: I/O low for BUSY clocks
busy:   ld    r4, [BUSY]
        lo    IO
hold:   call  fall
        djnz  r4, hold
        hi    IO
        jmp   main

; r2 = number of a byte below 32: r1 = the address of its protection word, r6 = the word, r4 = its bit
protbit:
        mov   r4, r2
        andi  r4, 15
        ldi   r6, 1
        cmpi  r4, 0
        bz    shifted
shift:  shl   r6, r6
        addi  r4, -1
        bnz   shift
shifted:
        mov   r4, r6
        ldi   r6, PROT
        tsti  r2, 16
        bz    word
        addi  r6, 1
word:   own   r1, r6
        ld    r6, [r1]
        ret

; ------------------------------------------------------------------ edges of CLK; RST high ends everything
rise:   tstp  RST, 1
        bnz   reset
        tstp  CLK, 0
        bz    rise
up:     tstp  RST, 1
        bnz   reset
        tstp  CLK, 1
        bz    up
        ret
fall:   tstp  RST, 1
        bnz   reset
        tstp  CLK, 1
        bz    fall
down:   tstp  RST, 1
        bnz   reset
        tstp  CLK, 0
        bz    down
        ret
