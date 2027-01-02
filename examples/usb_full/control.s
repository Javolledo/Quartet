; USB full speed, thread 3 of 3: the requests of endpoint 0, chapter 9 of USB 2.0 and the serial port class.
; It has time: until it has an answer ready, the receiver says NAK. usb_full.py fills the constants and the table.

; ---- page of the receiver, from r5 on. The same numbers as in receive.s
.equ TOK0, 0
.equ TOK1, 1
.equ TOK2, 2
.equ OUT0_HAND, 3
.equ IN0_FIRST, 4
.equ IN1_FIRST, 5
.equ IN2_FIRST, 6
.equ IN1_STOP, 7
.equ IN1_PID, 8
.equ OUT1_HAND, 9
.equ OUT1_ROOM, 10
.equ OUT1_PID, 11
.equ IN0_AT, 12
.equ IN0_BYTES, 13
.equ N_STATE, 12
.equ OUT0_WORDS, 15             ; words of the data that came for endpoint 0, or 0
.equ INIT, 24
.equ AT_CONTROL, 55
; ---- own page
.equ CONFIG, 0
.equ LINES, 1                   ; bit 0 DTR, the terminal is open. Bit 1 RTS
.equ CODING, 2                  ; 4 words: bit/s, stop bits, parity, data bits
.equ LEFT, 6                    ; bytes of the answer from the present packet on
.equ PID, 7                     ; SYNC and PID of the present packet
.equ STAGE, 8                   ; what the next event of endpoint 0 means
.equ NEXT_TOK, 9                ; TOK0 after the end of this request
.equ HALT_IN1, 10               ; 1: halted
.equ HALT_OUT1, 11
.equ HALT_IN2, 12
.equ INDEX, 13                  ; of the request, and its length
.equ LENGTH, 14
; ---- constants
.equ RECEIVER, 16               ; address of its page
.equ CONTROL_FLIP, 27           ; what changes between the addresses of both buffers
.equ W_ACK, 17
.equ W_NAK, 18
.equ W_STALL, 19
.equ W_DATA0, 20
.equ W_DATA1, 21
.equ FLIP, 22
.equ TOK_ZERO, 23               ; endpoint 0 of address 0
.equ TOK_EP1, 24                ; what changes in a token from endpoint 0 to 1
.equ TOK_EP2, 25
.equ TOK_NONE, 26
.equ TOK_BITS, 28               ; 7 words: what each bit of the address changes in a token
.equ TABLE, 36                  ; requests: type and request, value, index, answer
.equ N_REQUESTS, 28
.equ N_CONFIGURED, 15           ; the last ones only exist with a configuration

.equ N_BUFFERS, 2
.equ NO_LIMIT, 100              ; no number of full buffers
.equ S_ANSWER, 0
.equ S_ADDRESS, 1
.equ S_CODING, 2
.equ N_CODING, 7                ; bytes. With the CRC they are 5 words, and 8 bits in the last one or 9 with a stretched bit
.equ W_CODING, 5

        teste MAIL0 | MAIL1     ; drop any old request from before a stop
        ld    r5, [RECEIVER]
reset:  mov   r1, r5
        ldi   r2, N_STATE
copy:   ld    r7, [r1+INIT]
        st    r7, [r1]
        addi  r1, 1
        djnz  r2, copy
        ldi   r0, 0
        st    r0, [r5+OUT0_WORDS]
        st    r0, [CONFIG]
        st    r0, [LINES]
        st    r0, [STAGE]
        notify 1
idle:   waite MAIL0 | MAIL1, get
event:  cmpi  r7, 3
        bz    reset
        tsti  r7, 1
        bnz   setup

; ---- the USB host has the present packet, or it has sent data
        ld    r0, [STAGE]
        ld    r1, [r5+OUT0_WORDS]
        or    r1, r1
        bnz   came
        cmpi  r0, S_ADDRESS
        bnz   more
        ld    r7, [NEXT_TOK]
        st    r7, [r5+TOK0]
more:   ld    r1, [r5+IN0_AT]
        addi  r1, 4
        st    r1, [r5+IN0_AT]
        ld    r7, [PID]
        ld    r1, [FLIP]
        xor   r7, r1
        st    r7, [PID]
        ld    r1, [LEFT]
        addi  r1, -8
        bnn   left
        ldi   r1, 0             ; an empty packet, also if the USB host asks for more than there is
left:   st    r1, [LEFT]
        jmp   publish
came:   ldi   r7, 0
        st    r7, [r5+OUT0_WORDS]
        cmpi  r0, S_CODING
        bnz   idle              ; the end of an answer
        cmpi  r1, W_CODING
        bnz   refuse
        ld    r7, LU.STAT       ; of the same packet: the next one needs 100 clocks
        swap  r7, r7
        addi  r7, 0x10
        tsti  r7, 0x80
        bz    refuse
        jal   r4, last
        st    r6, [CODING]
        st    r0, [CODING+1]
        ld    r7, [INDEX]
        st    r7, [CODING+2]
        ld    r7, [LENGTH]
        st    r7, [CODING+3]
        notify 2
        ldi   r7, S_ANSWER      ; the next event is the ACK of the status stage
        st    r7, [STAGE]
ready:  ldi   r1, 0

; ---- r1 bytes left: the next packet has up to 8 of them
publish:
        ldi   r2, 8
        cmp   r1, r2
        bnn   full
        mov   r2, r1
full:   st    r2, [r5+IN0_BYTES]
        ld    r3, [PID]
give:   teste MAIL0 | MAIL1, get
        bnz   event             ; a new request: this answer is old
        st    r3, [r5+IN0_FIRST]
        jmp   idle

; ---- copies the last good packet of endpoint 0, before the receiver writes there again. Returns to r4, changes r3, r7
last:   ld    r3, [r5+AT_CONTROL]
        ld    r7, [CONTROL_FLIP]
        xor   r3, r7
        ld    r6, [r3]          ; type and request
        ld    r0, [r3+1]        ; value
        ld    r7, [r3+2]
        st    r7, [INDEX]
        ld    r7, [r3+3]
        st    r7, [LENGTH]
        jr    r4

setup:  jal   r4, last
        ld    r7, [W_DATA1]
        st    r7, [PID]
        ldi   r7, S_ANSWER
        st    r7, [STAGE]
        ld    r7, [W_NAK]       ; the receiver did it before, but this thread can have had an old answer on its way
        st    r7, [r5+IN0_FIRST]
        st    r7, [r5+OUT0_HAND]
        ldi   r1, TABLE
        own   r1, r1
        ldi   r2, N_REQUESTS
find:   ld    r3, [r1]
        cmp   r3, r6
        bnz   next
        ld    r3, [r1+1]
        cmp   r3, r0
        bz    value
        addi  r3, 1             ; 0xFFFF: any value
        bnz   next
value:  ld    r3, [r1+2]
        ld    r7, [INDEX]
        cmp   r3, r7            ; index
        bz    found
next:   addi  r1, 4
        djnz  r2, find
refuse: ld    r3, [W_STALL]
        st    r3, [r5+OUT0_HAND]
        jmp   give

found:  cmpi  r2, N_CONFIGURED+1
        bnn   legal
        ld    r7, [CONFIG]
        cmpi  r7, 0
        bz    refuse
legal:  ld    r7, [W_ACK]
        st    r7, [r5+OUT0_HAND]
        ld    r2, [r1+3]
        own   r7, r2
        swap  r1, r2
        andi  r1, 0xFF
        bz    order
        st    r7, [r5+IN0_AT]
        ld    r7, [LENGTH]
        cmp   r7, r1
        bnn   whole
        mov   r1, r7            ; the USB host asked for less
whole:  st    r1, [LEFT]
        jmp   publish
order:  st    r1, [LEFT]
        ld    r3, [W_NAK]
        jr    r7                ; without data for the USB host, the answer is the address of some code

set_coding:
        ld    r7, [LENGTH]
        cmpi  r7, N_CODING
        bnz   refuse
        ldi   r7, S_CODING
        st    r7, [STAGE]
        jmp   idle
set_lines:
        st    r0, [LINES]
        notify 2
        jmp   ready
set_address:
        ld    r3, [TOK_ZERO]
        ldi   r1, TOK_BITS
        own   r1, r1
bit:    tsti  r0, 1
        bz    zero
        ld    r7, [r1]
        xor   r3, r7
zero:   addi  r1, 1
        shr   r0, r0
        bnz   bit
        st    r3, [NEXT_TOK]
        ldi   r7, S_ADDRESS
        st    r7, [STAGE]
        jmp   ready
set_config:                     ; r3 is W_NAK
        st    r0, [CONFIG]
        notify 1
        st    r3, [r5+IN1_FIRST]
        st    r3, [r5+IN2_FIRST]
        ldi   r7, 0
        st    r7, [HALT_IN1]
        st    r7, [HALT_OUT1]
        st    r7, [HALT_IN2]
        st    r7, [r5+IN1_STOP]
        ldi   r7, N_BUFFERS
        st    r7, [r5+OUT1_ROOM]
        ld    r7, [W_ACK]
        st    r7, [r5+OUT1_HAND]
        ld    r7, [W_DATA0]
        st    r7, [r5+IN1_PID]
        st    r7, [r5+OUT1_PID]
        ld    r3, [TOK_NONE]
        mov   r2, r3
        cmpi  r0, 0
        bz    tokens
        ld    r2, [r5+TOK0]
        ld    r3, [TOK_EP1]
        xor   r3, r2
        ld    r7, [TOK_EP2]
        xor   r2, r7
tokens: st    r3, [r5+TOK1]
        st    r2, [r5+TOK2]
        jmp   ready

data_interface:                 ; SET_INTERFACE: as if both endpoints were new, 9.1.1.5
        jal   r4, open_in1
        jmp   clear_out1
open_in1:                       ; r0 is 0 and r3 is W_NAK
        ld    r7, [W_DATA0]
        st    r7, [r5+IN1_PID]
        st    r0, [HALT_IN1]
        st    r0, [r5+IN1_STOP]
        st    r3, [r5+IN1_FIRST]
        jr    r4
clear_in1:
        jal   r4, open_in1
        jmp   ready
clear_out1:
        ld    r7, [W_DATA0]
        st    r7, [r5+OUT1_PID]
        st    r0, [HALT_OUT1]
        ldi   r7, N_BUFFERS
        st    r7, [r5+OUT1_ROOM]
        ld    r7, [W_ACK]
        st    r7, [r5+OUT1_HAND]
        jmp   ready
clear_in2:
        st    r0, [HALT_IN2]
        st    r3, [r5+IN2_FIRST]
        jmp   ready
halt_in1:
        ldi   r0, 1
        ld    r3, [W_STALL]
        st    r0, [HALT_IN1]
        st    r3, [r5+IN1_STOP]
        ldi   r2, 8             ; the answer thread can be about to write what was right before
wait:   djnz  r2, wait
        st    r3, [r5+IN1_FIRST]
        jmp   ready
halt_out1:
        ldi   r0, 1
        ld    r3, [W_STALL]
        st    r0, [HALT_OUT1]
        ldi   r7, NO_LIMIT
        st    r7, [r5+OUT1_ROOM]
        st    r3, [r5+OUT1_HAND]
        jmp   ready
halt_in2:
        ldi   r0, 1
        ld    r3, [W_STALL]
        st    r0, [HALT_IN2]
        st    r3, [r5+IN2_FIRST]
        jmp   ready
