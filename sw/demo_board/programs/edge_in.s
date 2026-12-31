; The time at which this thread sees uio0 go up, in word 32 of the page.
.pin P, uio0
        waitp P, 1
        now   r1
        st    r1, [32]
        notify 1
end:    jmp   end
