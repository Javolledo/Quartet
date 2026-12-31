; A square wave on uo0 whose half period, in clocks, is word 16 of the page.
.pin W, uo0
        ld    r1, [16]
        sync  r1
loop:   hi    W, t
        waitt r1
        lo    W, t
        waitt r1
        jmp   loop
