; I2C controller on one thread, without a line unit. The host writes a list of commands into the page and raises the
; mailbox; the thread makes the START, runs the list, and reports how it ended. Both wires are open drain (the pin
; matrix does it), so driving a 1 releases.
;
; A bit takes 15 instructions at 1 MHz. SDA moves 16 clocks after SCL falls and SCL is released 32 clocks after, on every
; path, by counting instructions. The high time and the period hang on one deadline per bit:
;   D (waitt B)  last moment to find SCL high without making the period longer
;   E (waitt C)  end of the high time
; If SCL is not high at D (a target stretches, or the pull-up is slow) the high time counts from when it is.
.pin SDA, uio0
.pin SCL, uio1

.equ DONE, 0            ; thread: lists finished
.equ RESULT, 1          ; thread: how the last one ended
.equ AT, 2              ; thread: address of the command where it ended
.equ TRIES, 3           ; thread: arbitrations lost in it
.equ RECOVERED, 4       ; thread: 1 if it needed the nine clocks
.equ A, 5               ; host: SCL low time minus 24 clocks
.equ B, 6               ; host: from the release of SCL to D, minus the same
.equ C, 7               ; host: from D to E, the high time
.equ PAUSE, 8           ; host: setup and hold of START and STOP
.equ FREE, 9            ; host: both wires high this long before a START
.equ CHUNK, 10          ; host: the stretch limit is NCHUNK waits of CHUNK clocks
.equ NCHUNK, 11
.equ RETRIES, 12        ; host: lost arbitrations before giving up
.equ BUSY, 13           ; host: longest wait for another controller, in units of 65536 clocks
.equ T0, 14             ; TIMEH when the list started
.equ SAVE, 15
.equ COUNT, 16
.equ PULSES, 17
.equ LIST, 32           ; host: the commands. A read leaves its byte in bits 15:8 of its own word

.equ OK, 1
.equ NACK, 2
.equ LOST, 3
.equ SCL_HELD, 4
.equ SDA_STUCK, 5
.equ BUS_BUSY, 6

; Commands: a byte to write is byte<<8 | 0x80 (the 0x80 is the released ninth bit, which also ends the loop); 0 is STOP,
; 1 a repeated START, 2 a read with ACK and 3 a read with NACK.
.equ WRITE_MARK, 0x80
.equ REPEATED, 1

; r0 command, r1 A, r2 B, r3 C, r4 scratch and bit count, r5 return address
        hi SDA
        hi SCL
        ld r1, [A]
        ld r2, [B]
        ld r3, [C]

idle:   waite MAIL0
        ld r4, SYS.TIMEH
        st r4, [T0]
        ldi r4, 0
        st r4, [TRIES]
        st r4, [RECOVERED]

; ------------------------------------------------------------------ wait until the bus is free
free:   ldi r0, LIST                ; the list runs from its start, also after a lost arbitration
        own r0, r0
        call stretch                ; SCL high
        ld r4, [FREE]
        sync r4
quiet:  tstp SDA, 1
        bz sda_low
        tstp SCL, 1
        bz clocked                  ; somebody else is using it
        bndue quiet

start:  lo SDA                      ; START, or repeated START
        ld r4, [PAUSE]
        sync r4
        ld osr, [r0]                ; after a START the command is a byte to write; loaded now to move SDA in time
        waitp SCL, 0, to            ; a controller that started with us may pull first
        lo SCL
        nop                         ; as many instructions to nbit as after a bit
        jmp nbit

next:   ld osr, [r0]
        tsti osr, WRITE_MARK
        bnz nbit
        cmpi osr, REPEATED
        bz restart
        bn stop
        jmp read

; ------------------------------------------------------------------ one byte out and its acknowledge
; Two copies of the bit, because only after a 1 has SDA to be compared: low there means that another controller sends 0.
one:    waitt r2
        hi SCL
        waitp SCL, 1, to
        bnz one_up
        call stretch
one_up: in SDA, msb
        waitt r3
        waitp SCL, 0, to            ; another controller may end the high time
        lo SCL
        tsti isr, 1
        bz sda_was_low
nbit:   addi osr, 0                 ; n: the next bit. z: all nine have gone
        out SDA, msb
        sync r1
        bn one
        waitt r2                    ; a 0
        hi SCL
        bz nacked                   ; the ninth was not acknowledged: SDA is low, this is already the STOP
        waitp SCL, 1, to
        bnz zero_up
        call stretch
zero_up:
        waitt r3
        waitp SCL, 0, to
        lo SCL
        nop                         ; as many instructions to nbit as after a 1
        jmp nbit

sda_was_low:
        addi osr, 0
        bnz lost                    ; in a data bit. In the ninth it is the acknowledge
        addi r0, 1
        jmp next

; ------------------------------------------------------------------ one byte in, and our ACK or NACK
read:   tsti osr, 1
        ldi osr, 0
        bz read_go
        ldih osr, 0x80              ; NACK: released
read_go:
        hi SDA
        ldi isr, 0
        ldi r4, 8
        sync r1
rbit:   waitt r2
        hi SCL
        waitp SCL, 1, to
        bnz read_up
        call stretch
read_up:
        in SDA, msb
        waitt r3
        waitp SCL, 0, to
        lo SCL
        djnz r4, rmore
        out SDA, msb                ; ACK or NACK
        nop
        nop
        sync r1
        nop
        waitt r2
        hi SCL
        waitp SCL, 1, to
        bnz ack_up
        call stretch
ack_up: in SDA, msb
        waitt r3
        waitp SCL, 0, to
        lo SCL
        hi SDA
        tsti isr, 1
        bnz keep
        ld r4, [r0]
        tsti r4, 1
        bnz lost                    ; we refused the byte and somebody else did not
keep:   shr isr, isr                ; without the acknowledge
        swap isr, isr
        ld r4, [r0]
        andi r4, 3                  ; the command stays, so that the list can be run again
        or isr, r4
        st isr, [r0]
        addi r0, 1
        jmp next
rmore:  nop                         ; as many instructions as on the way to nbit
        nop
        nop
        sync r1
        jmp rbit

; ------------------------------------------------------------------ conditions
restart:
        hi SDA
        call pause
        hi SCL
        call stretch
        call pause
        tstp SDA, 1
        bz lost
        addi r0, 1
        jmp start

nacked: ldi r4, NACK
        jmp stop_up
stop:   lo SDA
        call pause
        hi SCL
        ldi r4, OK
stop_up:
        st r4, [RESULT]
        call stretch
        call pause
        hi SDA
        call pause                  ; the rise of SDA, and the bus free time
        tstp SDA, 1
        bnz finish                  ; bnz: it is high
        jmp lost                    ; somebody else holds it

; ------------------------------------------------------------------ how a list ends
scl_held:
        ldi r4, SCL_HELD
        jmp give_up
sda_stuck:
        ldi r4, SDA_STUCK
        jmp give_up
bus_busy:
        ldi r4, BUS_BUSY
        jmp give_up
lost_for_good:
        ldi r4, LOST
give_up:
        hi SDA
        hi SCL
        st r4, [RESULT]
finish: st r0, [AT]
        ld r4, [DONE]
        addi r4, 1
        st r4, [DONE]
        notify 1
        jmp idle

; ------------------------------------------------------------------ lost arbitration
; Lets go of both wires, waits for the STOP of the winner and runs the list again.
lost:   hi SDA
        hi SCL
        ld r4, [TRIES]
        addi r4, 1
        st r4, [TRIES]
        ld r7, [RETRIES]
        cmp r7, r4
        bn lost_for_good
watch:  ld r4, [CHUNK]
        sync r4
edge:   waitp SDA, 0, to
        bz no_stop
        waitp SDA, 1, to
        bz no_stop
        tstp SCL, 1
        bz edge                     ; a data bit
        jmp free
no_stop:                            ; SDA has not moved for a whole chunk
        call busy_check
        tstp SCL, 0
        bnz watch                   ; bnz: it is low, so somebody is clocking
        jmp free                    ; the STOP was missed, or SDA is stuck: the look for a free bus decides

; ------------------------------------------------------------------ the bus is not free
clocked:
        call busy_check
        jmp free

; SDA low. With SCL high all the time that the limit allows, a device is stuck.
sda_low:
        ld r4, [NCHUNK]
        st r4, [COUNT]
low1:   ld r4, [CHUNK]
        sync r4
low2:   tstp SDA, 0
        bz clocked                  ; SDA came up
        tstp SCL, 1
        bz clocked
        bndue low2
        ld r4, [COUNT]
        addi r4, -1
        st r4, [COUNT]
        bnz low1

; UM10204 3.1.16: up to nine clocks, until the device lets go, and then a STOP. Once per list. A target that was
; receiving would take nine clocks as a byte of 0xFF, so the STOP comes as soon as SDA is free.
        ld r4, [RECOVERED]
        cmpi r4, 0
        bnz sda_stuck
        ldi r4, 1
        st r4, [RECOVERED]
        ldi r4, 9
        st r4, [PULSES]
pulse:  lo SCL
        call pause
        hi SCL
        call stretch
        call pause
        tstp SDA, 1
        bnz try_stop                ; bnz: it is high
count:  ld r4, [PULSES]
        addi r4, -1
        st r4, [PULSES]
        bnz pulse
try_stop:                           ; also after the ninth: a device lets go when SCL falls
        lo SCL
        call pause
        lo SDA
        call pause
        hi SCL
        call stretch
        call pause
        hi SDA
        call pause
        tstp SDA, 1
        bnz free                    ; bnz: it is high, the STOP was made
        ld r4, [PULSES]
        cmpi r4, 0
        bnz count
        jmp sda_stuck

; ------------------------------------------------------------------ subroutines
; Waits until SCL is high, at most the stretch limit, and leaves the deadline at now. Keeps r4.
stretch:
        st r4, [SAVE]
        ld r4, [NCHUNK]
        st r4, [COUNT]
wait1:  ld r4, [CHUNK]
        sync r4
        waitp SCL, 1, to
        bnz high
        ld r4, [COUNT]
        addi r4, -1
        st r4, [COUNT]
        bnz wait1
        jmp scl_held
high:   ldi r4, 0
        sync r4
        ld r4, [SAVE]
        ret

pause:  ld r4, [PAUSE]
        sync r4
        waitt r4
        ret

; Ends the list if it has waited too long for the bus.
busy_check:
        ld r4, SYS.TIMEH
        ld r7, [T0]
        sub r4, r7
        ld r7, [BUSY]
        cmp r7, r4
        bn bus_busy
        ret
