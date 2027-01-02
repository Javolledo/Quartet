; A reader of a memory card SLE4442. The host writes an operation and raises the mailbox. One thread.
.pin RST, uio0
.pin CLK, uio1
.pin IO, uio2

.equ OP, 0              ; host: 1 reset and ATR, 2 command and read, 3 command and wait, 4 interrupt
.equ HALF, 1            ; host: half a period of CLK in clocks
.equ CMD, 2             ; host: control byte low, address high
.equ DATA, 3            ; host: the data byte
.equ COUNT, 4           ; host: bytes to read. Thread: clocks that the processing took
.equ DONE, 5            ; thread: operations finished
.equ BUF, 16            ; thread: one byte in each word

        lo    RST
        lo    CLK
        hi    IO
idle:   waite MAIL0             ;! old MAIL0: host order given before start must run (clocked_family.py:197)
        ld    r3, [HALF]
        ld    r0, [OP]
        mov   r1, r3
        shr   r1, r1                    ; a quarter: I/O moves in the middle of the low time of CLK
        sync  r3
        cmpi  r0, 1
        bz    atr
        cmpi  r0, 4
        bz    intr

; START, 24 bits with the lowest first, STOP
        hi    CLK
        waitt r3
        lo    IO
        waitt r3
        lo    CLK
        ld    r6, [CMD]
        ldi   r4, 16
        call  put
        ld    r6, [DATA]
        ldi   r4, 8
        call  put
        waitt r1
        lo    IO
        waitt r1
        hi    CLK
        waitt r3
        hi    IO
        waitt r3
        lo    CLK                       ; the card answers from here
        waitt r3
        cmpi  r0, 3
        bz    wait
        ld    r2, [COUNT]
        jmp   read

atr:    hi    RST
        waitt r3
        hi    CLK
        waitt r3
        lo    CLK
        waitt r3
        lo    RST
        waitt r3
        ldi   r2, 4
read:   ldi   r5, BUF
        own   r5, r5
byte:   ldi   r4, 8
bit:    hi    CLK
        waitt r3
        in    IO
        lo    CLK
        waitt r3
        djnz  r4, bit
        swap  r1, r7
        andi  r1, 0xFF
        st    r1, [r5]
        addi  r5, 1
        djnz  r2, byte
        jmp   finish

wait:   ldi   r4, 0
clock:  hi    CLK
        waitt r3
        lo    CLK
        waitt r3
        addi  r4, 1
        tstp  IO, 1
        bz    clock
        st    r4, [COUNT]
        jmp   finish

intr:   hi    RST
        waitt r3
        lo    RST
        waitt r3

finish: ld    r0, [DONE]
        addi  r0, 1
        st    r0, [DONE]
        jmp   idle

; r4 bits of r6, the lowest first, each with a pulse of CLK
put:    waitt r1
        out   IO
        waitt r1
        hi    CLK
        waitt r3
        lo    CLK
        djnz  r4, put
        ret
