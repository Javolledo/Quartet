; The pins of an MCP23008 port expander. A second thread beside examples/i2c/target.s, which serves the registers: this
; one makes the pins uio0 to uio5 follow them. A register is a byte of that thread's page, the even one in the high
; half of its word. Bits 6 and 7 of the port have no pin: uio6 and uio7 carry the I2C bus.
;
; A write of GPIO is a write of OLAT, also if the pins have that level already (DS21919, 1.6.10), so the content of GPIO
; does not tell. bus_family.py adds two instructions to target.s: it leaves the register and the byte of each write in
; its page before it counts it. A turn of this loop takes 2 us, and a byte on the bus 22 us.
.equ REGS, 0            ; host: address of the first register word of the target
.equ COUNT, 3           ; of the target: bytes written
.equ WHERE, 4           ; and the register of the last one
.equ WHAT, 5            ; and the byte


        ldi   r4, 0
        own   r4, r4
        ld    r4, [r4+REGS]
        swap  r5, r4
        andi  r5, 0xFF
        swap  r5, r5                ; the page of the target
        ld    r2, [r5+COUNT]        ; what this thread has seen
loop:   ld    r1, [r5+COUNT]
        cmp   r1, r2
        bz    same
        mov   r2, r1
        ld    r1, [r5+WHERE]
        cmpi  r1, 9
        bnz   same
        ld    r1, [r5+WHAT]         ; GPIO: to register 10, OLAT
        swap  r1, r1
        st    r1, [r4+5]
same:   ld    r3, [r4+5]
        swap  r3, r3
        andi  r3, 0xFF              ; OLAT
        ld    r6, [r4]              ; registers 0 IODIR and 1 IPOL
        swap  r1, r6
        andi  r1, 0x3F              ; IODIR, 1 = input
        swap  r0, r1
        st    r0, SYS.PORTZ         ; release the inputs
        not   r0, r1
        andi  r0, 0x3F
        swap  r0, r0
        or    r0, r3
        st    r0, SYS.PORT          ; drive the outputs
        ld    r0, SYS.PINS          ; GPIO is the level of every pin, also of an output
        xor   r0, r6
        andi  r0, 0x3F
        st    r0, [r4+4]            ; register 8, INTCAP, is 0: no interrupts
        jmp   loop
