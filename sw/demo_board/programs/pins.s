; Moves every pin with each instruction that can, one phase at a time. Each phase ends with notify and waits
; for the host. Runs in thread 0.
.data 16, 0xFF5A          ; SYS.PORT: drive all of uio
.data 17, 0xFFA5
.data 18, 0xFF00          ; SYS.PORTZ: release all of uio
        ld    r1, [16]            ; phase 1
        st    r1, SYS.PORT
        hi    uo0
        lo    uo1
        hi    uo4
        lo    uo5
        hi    uo6
        lo    uo7
        notify 1
        waite MAIL0
        ld    r1, [17]            ; phase 2: the opposite
        st    r1, SYS.PORT
        lo    uo0
        hi    uo1
        lo    uo4
        hi    uo5
        lo    uo6
        hi    uo7
        notify 1
        waite MAIL0
        ld    r1, [18]            ; phase 3: release, and the pair option
        st    r1, SYS.PORTZ
        hi    uo0, pair=uo1
        hi    uo4, pair=uo5
        lo    uo6, pair=uo7
        notify 1
        waite MAIL0
        hi    uio0                ; phase 4: hi, lo and z one pin at a time
        lo    uio1
        z     uio2
        lo    uio3
        hi    uio4, pair=uio5
        lo    uio6
        hi    uio7
        notify 1
        waite MAIL0
        li    r6, 0x00A5          ; phase 5: out, four pins, at a deadline and with a clock
        out   uio0, x4
        out   uio4, x4
        li    r6, 0x0009
        out   uo0, x4
        li    r6, 0x0000          ; uo5 down, at a deadline
        ldi   r2, 40
        sync  r2
        out   uo5, t
        waitt r2
        li    r6, 0x0000
        hi    uo7
        out   uo6, clk=uo7        ; data 0, clock low
        li    r6, 0x0001
        hi    uo7
        out   uo6, clk=uo7        ; data 1, clock low
        notify 1
        waite MAIL0
        st    r1, SYS.PORTZ       ; phase 6: the host drives, the thread reads
        notify 1
        waite MAIL0
        li    r7, 0
        in    uio4, msb, x4
        in    uio0, msb, x4
        st    r7, [32]
        li    r7, 0
        in    ui3, msb
        in    ui4, msb
        in    ui5, msb
        in    ui6, msb
        in    ui7, msb, clk=uo7   ; the clock goes up
        st    r7, [33]
        notify 1
        waitp ui7, 1
        notify 2
end:    jmp   end
