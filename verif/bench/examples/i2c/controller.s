.pin SDA, uio0
.pin SCL, uio1
.equ LOW, 80
.data 0, 0x9080       ; 0x48 write, then release for ACK
.data 1, 0x1280       ; register
.data 2, 0xa680       ; value
.data 3, 0x9180       ; 0x48 read
.data 4, 0xff80       ; receive, then NACK

        ldi r0, LOW
        ldi r2, 56
        ldi r3, 100
again:  waite MAIL0
        call start
        ld osr, [0]
        call send
        ld osr, [1]
        call send
        ld osr, [2]
        call send
        call stop

        call start
        ld osr, [0]
        call send
        ld osr, [1]
        call send
        call start
        ld osr, [3]
        call send
        ld osr, [4]
        call bits
        shr isr, isr
        andi isr, 255
        st isr, [5]
        call stop
        notify 1
        jmp again

start:  z SDA
        sync r3
        waitt r3
        z SCL
        waitp SCL, 1
        sync r2
        waitt r2
        lo SDA
        sync r2
        waitt r2
        lo SCL
        ret

stop:   lo SDA
        sync r3
        waitt r3
        z SCL
        waitp SCL, 1
        sync r2
        waitt r2
        z SDA
        sync r3
        waitt r3
        ret

send:   jal r4, shift
        tsti isr, 1
        bnz nack
        ret
nack:   notify 2
halt:   jmp halt
bits:   mov r4, r5
shift:  ldi r1, 9
; Steady state measured from the preceding lo SCL. One slot every four
; clocks. Release at +92. A 20 ns rise lets waitp complete at +96.
loop:   sync r0
        addi osr, 0
        bn one
        lo SDA
        jmp ready
one:    z SDA
ready:  shl osr, osr
        waitt r2
        z SCL
        waitp SCL, 1
        sync r2
        in SDA, msb
        waitt r2
        lo SCL
        djnz r1, loop
        jr r4
