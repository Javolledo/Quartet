; PDI device: takes the instructions of a programmer, and answers from a window of 256 bytes of memory.
; The bits are in target.v. It does not fit in one page: the second half is in the page of the partner thread, which
; begins there with a program of its own. It looks at the clock and says when it has stopped.
.pin CLK, uio0
.equ STOPPED, 9000      ; clocks without a whole period: 150 us at 60 MHz. The standard says below about 10 kHz
; Every good byte of the programmer also goes to a ring for the host computer.
.equ HEAD, 0            ; bytes put in the ring since the load
.equ ERRORS, 1          ; frames with a wrong parity or stop bit, and collisions
.equ BREAKS, 2
.equ STOPS, 3           ; times that the clock stopped
.equ STATUS, 4          ; the control and status registers, in their order
.equ RESET, 5
.equ CTRL, 6
.equ BASE_HI, 7         ; bits 31:16 of the window while it can be used, and another value while it is locked
.equ BASE_LO, 8
.equ MEMORY, 9          ; where the window is in the data memory
.equ OPEN_HI, 10        ; BASE_HI with the key
.equ LOCKED_HI, 11      ; BASE_HI without it
.equ GUARD_TXC, 12      ; the guard time: words of this many bits minus one
.equ GUARD_N, 13        ; how many of them
.equ REPEAT, 14
.equ SIZE, 15
.equ COUNT, 16
.equ OP, 17             ; the instruction, and then the words of guard time to send
.equ INC, 18            ; 0: after the instruction the pointer goes back to where it was
.equ PTR_LO, 19
.equ PTR_HI, 20
.equ FRAME_TXC, 21      ; 12 bits, and how to drive them
.equ KEY, 24            ; 8 words
.equ RING, 128          ; 128 words

.equ LU_ON, 0x0A83      ; TXEN, RXEN, FABEN, 11 bits per word: data, parity and two stop bits
.equ LU_NO_TX, 0x0A82
.equ STOP_BITS, 0x600
.equ NVMEN, 2
.equ IN_RESET, 0x59
.equ FLIP, 0            ; not 0 only for the planted error

; r2, r3 the pointer. r4 STOP_BITS. r5 link. r7 HEAD.
        ld    r7, [HEAD]
        li    r4, STOP_BITS
        ldi   r2, 0
        ldi   r3, 0
        teste MAIL0
        jmp   fresh

; The clock has stopped: the interface is off. As after the load, but the memory stays.
silent: ld    r0, [STOPS]
        addi  r0, 1
        st    r0, [STOPS]
fresh:  ldi   r0, 0
        st    r0, LU.CTRL       ; also forgets half a frame
        ld    r1, LU.RXD        ; drop any old word and clear LU.RXF
        teste LU.EV0            ; and any old collision
        st    r0, [STATUS]
        st    r0, [RESET]
        st    r0, [CTRL]
        ldi   r0, 15
        st    r0, [GUARD_TXC]
        ldi   r0, 8
        st    r0, [GUARD_N]     ; 128 bits
        ld    r0, [LOCKED_HI]
        st    r0, [BASE_HI]
        li    r0, LU_ON
        st    r0, LU.CTRL

next:   ldi   r0, 0
        st    r0, [REPEAT]
after_repeat:
        call  byte
        mov   r0, r1
        andi  r0, 3
        addi  r0, 1
        st    r0, [SIZE]
        st    r1, [OP]
        tsti  r1, 0x80
        bnz   control
        tsti  r1, 0x20
        bnz   indirect

; LDS, STS
        shr   r0, r1
        shr   r0, r0
        andi  r0, 3
        addi  r0, 1
        st    r0, [COUNT]
        ldi   r0, 0
        st    r0, [REPEAT]
        st    r0, [INC]         ; the pointer keeps the address of the instruction
        jal   r6, pointer
access: st    r2, [PTR_LO]
        st    r3, [PTR_HI]
        ld    r1, [OP]
        tsti  r1, 0x40
        bnz   store

; Read: LDS, LD
        jal   r6, turn
load:   ld    r6, [SIZE]
load1:  ldi   r1, 0             ; what is outside the window reads 0
        ld    r0, [BASE_HI]
        cmp   r0, r3
        bnz   loaded
        ld    r0, [BASE_LO]
        xor   r0, r2
        swap  r5, r0
        andi  r5, 0xFF
        bnz   loaded
        ld    r5, [MEMORY]
        or    r0, r5
        ld    r1, [r0]
loaded: call  answer
        addi  r2, 1
        bz    lcarry
lnext:  djnz  r6, load1
        ld    r0, [INC]
        cmpi  r0, 0
        bz    lback
lagain: ld    r0, [REPEAT]
        cmpi  r0, 0
        bz    next
        addi  r0, -1
        st    r0, [REPEAT]
        jmp   load
lcarry: addi  r3, 1
        jmp   lnext
lback:  ld    r2, [PTR_LO]
        ld    r3, [PTR_HI]
        jmp   lagain

; Write: STS, ST. With REPEAT this is the loop that limits the rate: 40 instructions for a byte.
store:  ld    r6, [SIZE]
store1: call  byte
        ld    r0, [BASE_HI]
        cmp   r0, r3
        bnz   stored
        ld    r0, [BASE_LO]
        xor   r0, r2
        swap  r5, r0
        andi  r5, 0xFF
        bnz   stored
        ld    r5, [MEMORY]
        or    r0, r5
        st    r1, [r0]
stored: addi  r2, 1
        bz    scarry
snext:  djnz  r6, store1
        ld    r0, [INC]
        cmpi  r0, 0
        bz    sback
sagain: ld    r0, [REPEAT]
        cmpi  r0, 0
        bz    next
        addi  r0, -1
        st    r0, [REPEAT]
        jmp   store
scarry: addi  r3, 1
        jmp   snext
sback:  ld    r2, [PTR_LO]
        ld    r3, [PTR_HI]
        jmp   sagain

; turn: the guard time. Nobody drives the line, and a word of the programmer ends the answer: see upset. r6 = link.
turn:   teste LU.EV0
        ld    r0, [GUARD_TXC]
        st    r0, LU.TXC
        ld    r0, [GUARD_N]
turn1:  st    r0, [OP]
        li    r1, 0xFFFF
        call  put
        ld    r0, [OP]
        addi  r0, -1
        bnz   turn1
        ld    r0, [FRAME_TXC]
        st    r0, LU.TXC
        jr    r6

; answer: sends the byte r1. put: sends the word r1.
answer: par   r0, r1
        swap  r0, r0
        or    r1, r0
        or    r1, r4
        shl   r1, r1            ; start bit
        ldi   r0, FLIP
        xor   r1, r0
put:    teste LU.EV0 | LU.RXF
        bnz   upset
        ld    r0, LU.STAT
        tsti  r0, 2
        bz    room
        teste MAIL0
        bz    put
        jmp   silent
room:   st    r1, LU.TXD
        ret

; byte: the next byte of the programmer, in r1. After an error it does not return.
none:   teste LU.EV0
        bnz   upset
        teste MAIL0
        bnz   silent
byte:   teste LU.RXF
        bz    none
        ld    r1, LU.RXD
        par   r0, r1
        bnz   bad
        cmp   r1, r4
        bn    bad
        andi  r1, 0xFF
        ldi   r0, RING
        or    r0, r7
        own   r0, r0
        st    r1, [r0]
        addi  r7, 1
        st    r7, [HEAD]
        ret

; Two BREAKs bring the device back, whatever it does: also an answer that waits for its guard time is forgotten.
upset:  ld    r0, LU.STAT
        tsti  r0, 8             ; no word: a collision
        bz    error
        ld    r1, LU.RXD
bad:    cmpi  r1, 0
        bz    break
error:  call  hush
        ld    r0, [ERRORS]
        addi  r0, 1
        st    r0, [ERRORS]
deaf:   teste MAIL0             ; until a BREAK
        bnz   silent
        teste LU.RXF
        bz    deaf
        ld    r1, LU.RXD
        cmpi  r1, 0
        bnz   deaf
break:  call  hush
        ld    r0, [BREAKS]
        addi  r0, 1
        st    r0, [BREAKS]
        jmp   next
hush:   li    r0, LU_NO_TX      ; what the line unit still has to send
        st    r0, LU.CTRL
        li    r0, LU_ON
        st    r0, LU.CTRL
        teste LU.EV0
        ret

; pointer: COUNT bytes of the programmer go to the pointer, the lowest first. The others stay. r6 = link.
pointer:
        call  byte
        swap  r2, r2
        andi  r2, 0xFF
        swap  r2, r2
        or    r2, r1
        ld    r0, [COUNT]
        addi  r0, -1
        bz    pend
        st    r0, [COUNT]
        call  byte
        andi  r2, 0xFF
        swap  r1, r1
        or    r2, r1
        ld    r0, [COUNT]
        addi  r0, -1
        bz    pend
        st    r0, [COUNT]
        call  byte
        swap  r3, r3
        andi  r3, 0xFF
        swap  r3, r3
        or    r3, r1
        ld    r0, [COUNT]
        addi  r0, -1
        bz    pend
        call  byte
        andi  r3, 0xFF
        swap  r1, r1
        or    r3, r1
pend:   jr    r6

; LD, ST
indirect:
        mov   r0, r1
        andi  r0, 4
        st    r0, [INC]
        tsti  r1, 8
        bz    access
        ld    r0, [SIZE]
        st    r0, [COUNT]
        tsti  r1, 0x40
        bz    ldptr
        jal   r6, pointer       ; ST ptr
        jmp   next
ldptr:  jal   r6, turn          ; LD ptr
        mov   r1, r2
        jal   r6, ldptr1
        swap  r1, r2
        jal   r6, ldptr1
        mov   r1, r3
        jal   r6, ldptr1
        swap  r1, r3
        jal   r6, ldptr1
ldptr1: andi  r1, 0xFF
        call  answer
        ld    r0, [COUNT]
        addi  r0, -1
        bz    next
        st    r0, [COUNT]
        jr    r6

; Up to the end of the page.
        .word 0
        .word 0
        .word 0
        .word 0
        .word 0

; ---- Page of the partner: offset 256. Its program: PDI_CLK has stopped ----
watch:  li    r1, STOPPED
run:    sync  r1
        waitp CLK, 0, to
        bz    stop
        waitp CLK, 1, to
        bnz   run
stop:   signal PAIR0
        waitp CLK, 0
        waitp CLK, 1
        jmp   run

; ---- The rest of the device ----
end:    jmp   next              ; these labels are too far from most of this page
counted:
        jmp   after_repeat

; LDCS, REPEAT, STCS, KEY
control:
        tsti  r1, 0x20
        bnz   key_or_repeat
        mov   r0, r1
        andi  r0, 0x0F
        st    r0, [COUNT]
        tsti  r1, 0x40
        bnz   stcs
        ldi   r1, 0             ; the others read 0
        cmpi  r0, 3
        bnn   ldcs1
        addi  r0, STATUS
        own   r0, r0
        ld    r1, [r0]
ldcs1:  st    r1, [PTR_LO]
        jal   r6, turn
        ld    r1, [PTR_LO]
        call  answer
        jmp   end

stcs:   call  byte
        ld    r0, [COUNT]
        cmpi  r0, 1
        bz    wreset
        bn    wstatus
        cmpi  r0, 2
        bz    wctrl
        jmp   end
wstatus:
        ldi   r0, 0             ; any write of NVMEN turns the access to the memories off: only the key sets it
        st    r0, [STATUS]
        ld    r0, [LOCKED_HI]
        st    r0, [BASE_HI]
        jmp   end
wreset: ldi   r0, 0             ; reads 1 while the device is in reset
        cmpi  r1, IN_RESET
        bnz   wr1
        ldi   r0, 1
wr1:    st    r0, [RESET]
        jmp   end
wctrl:  andi  r1, 7
        st    r1, [CTRL]
        ldi   r0, 128           ; the guard time is 128 bits, halved as many times as CTRL says, and 2 at least
        cmpi  r1, 7
        bnz   half0
        ldi   r1, 6
half0:  cmpi  r1, 0
        bz    guard
half:   shr   r0, r0
        djnz  r1, half
guard:  ldi   r1, 1             ; words of up to 16 bits
        cmpi  r0, 16
        bn    short
        shr   r0, r0
        shr   r0, r0
        shr   r0, r0
        shr   r1, r0
        ldi   r0, 16
short:  st    r1, [GUARD_N]
        addi  r0, -1
        st    r0, [GUARD_TXC]
        jmp   end

key_or_repeat:
        ldi   r0, 0
        st    r0, [REPEAT]
        st    r0, [PTR_LO]      ; of the key: bits that differ
        tsti  r1, 0x40
        bnz   key
        call  byte
        st    r1, [REPEAT]
        ld    r6, [SIZE]
        addi  r6, -1
        bz    counted
        call  byte
        swap  r1, r1
        ld    r0, [REPEAT]
        or    r0, r1
        st    r0, [REPEAT]
        addi  r6, -1
        bz    counted
more:   call  byte              ; bytes 3 and 4 of the count are not used
        djnz  r6, more
        jmp   counted

key:    ldi   r6, KEY
key1:   call  byte
        own   r5, r6
        ld    r0, [r5]
        xor   r1, r0
        ld    r0, [PTR_LO]
        or    r0, r1
        st    r0, [PTR_LO]
        addi  r6, 1
        cmpi  r6, KEY+8
        bnz   key1
        cmpi  r0, 0
        bnz   end
        ldi   r0, NVMEN
        st    r0, [STATUS]
        ld    r0, [OPEN_HI]
        st    r0, [BASE_HI]
        jmp   end
