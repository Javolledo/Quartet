; Waits for the host, raises flag 0 of another thread of the cluster, and waits for its own. Word 16 of the
; page says of which one: 1 the partner, 2 thread t XOR 2, 3 thread t XOR 3.
loop:   waite MAIL1
        ld    r1, [16]
        cmpi  r1, 1
        bz    pair
        cmpi  r1, 2
        bz    far
        signal FARPAIR0
        jmp   got
pair:   signal PAIR0
        jmp   got
far:    signal FAR0
got:    waite MAIL0
        notify 3
        jmp   loop
