; Raises uio0 in one exact clock and tells which: the deadline, in word 32 of the page.
.pin P, uio0
        lo    P
        ldi   r2, 200
        now   r1
        add   r1, r2
        at    r1
        hi    P, t
        st    r1, [32]
        waitt r2
        notify 1
end:    jmp   end
