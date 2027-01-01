; The pins of an MCP23008 port expander. A second thread beside examples/i2c/target.s, which serves the registers: this
; one makes the pins uio0 to uio5 follow them. A register is a byte of that thread's page, the even one in the high
; half of its word. Bits 6 and 7 of the port have no pin: uio6 and uio7 carry the I2C bus.
.equ REGS, 0            ; host: address of the first register word of the target

        ldi   r4, 0
        own   r4, r4
        ld    r4, [r4+REGS]
        ldi   r2, 0                 ; what this thread put in GPIO last
loop:   ld    r1, [r4+4]            ; registers 8 INTCAP and 9 GPIO
        andi  r1, 0xFF
        cmp   r1, r2
        bz    same
        mov   r2, r1                ; the controller has written GPIO, which is a write of register 10, OLAT
        swap  r3, r1
        st    r3, [r4+5]
same:   ld    r3, [r4+5]
        swap  r3, r3
        andi  r3, 0xFF              ; OLAT
        ld    r5, [r4]              ; registers 0 IODIR and 1 IPOL
        swap  r1, r5
        andi  r1, 0x3F              ; IODIR, 1 = input
        swap  r0, r1
        st    r0, SYS.PORTZ         ; release the inputs
        not   r0, r1
        andi  r0, 0x3F
        swap  r0, r0
        or    r0, r3
        st    r0, SYS.PORT          ; drive the outputs
        and   r5, r1                ; IPOL of the inputs
        ld    r0, SYS.PINS
        xor   r0, r5
        and   r0, r1
        not   r5, r1
        and   r5, r3                ; an output reads as its latch
        or    r0, r5
        andi  r0, 0x3F
        cmp   r0, r2
        bz    loop                  ; GPIO is written only when it changes,
        ld    r1, [r4+4]            ; and not over a write of the controller that came meanwhile
        andi  r1, 0xFF
        cmp   r1, r2
        bnz   loop
        st    r0, [r4+4]
        mov   r2, r0
        jmp   loop
