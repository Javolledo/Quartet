; I2C controller on one thread, without a line unit. The host writes a list of commands into the page and raises the
; mailbox; the thread makes the START, runs the list, and reports how it ended. Both wires are open drain (the pin
; matrix does it), so driving a 1 releases.
;
; A bit that is read gets a second look at SDA four clocks or more after the first, and counts as low only if both were:
; a spike of 50 ns (UM10204) covers one of them. A fall of SCL that ends a high time gets a second look too, two
; instructions later, and the wait goes on after a spike. At the deadline the wait and one branch pass before SCL is
; pulled, whatever was seen before it: a spike can make a period longer, not shorter.
;
; A bit takes 15 instructions at 1 MHz. SDA moves 16 clocks after SCL falls and SCL is released 32 clocks after, on every
; path, by counting instructions. The high time and the period hang on one deadline per bit:
;   D (waitt B)  last moment to find SCL high without making the period longer
;   E (waitt C)  end of the high time
; If SCL is not high at D (a target stretches, or the pull-up is slow) the high time counts from when it is.
; With a high time of 16 clocks or less (Fast-mode Plus at 60 MHz) the instructions give it by themselves: the driver
; takes every "waitt r3" out, D is then four clocks early, and the branch after the wait takes the free slot. After a
; 0 it also goes straight to fall.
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

idle:   waite MAIL0                 ;! old MAIL0: pending host transfer must run on restart (i2c.py _wait)
        ld r4, SYS.TIMEH
        st r4, [T0]
        ldi r4, 0
        st r4, [TRIES]
        st r4, [RECOVERED]

; ------------------------------------------------------------------ wait until the bus is free
free:   ldi r0, LIST                ; the list runs from its start, also after a lost arbitration
        own r0, r0
        call release                ; SCL high, with the same limit as in a bit
        ld r4, [FREE]
        sync r4
quiet:  tstp SDA, 1
        bz sda_low
        tstp SCL, 1
        bz clocked                  ; somebody else is using it
        bndue quiet

start:  lo SDA                      ; START, or repeated START
        ld r4, [PAUSE]
        ld osr, [r0]                ; after a START the command is a byte to write
        ldi isr, 1                  ; no bit was read: nothing to compare
hold:   sync r4
        jmp fall                    ; a controller that started with us may pull first

; ------------------------------------------------------------------ one byte out and its acknowledge
; Two copies of the bit, because only after a 1 has SDA to be compared: low there means that another controller sends 0.
one:    waitt r2
        hi SCL
        waitp SCL, 1, to
        bnz one_up
        call stretch
one_up: in SDA, msb
        in SDA, msb                 ; the second look
        waitt r3
fall:   waitp SCL, 0, to            ; another controller may end the high time
        bz fallen
        tstp SCL, 0
        bz fall                     ; a spike
fallen: lo SCL
        tsti isr, 3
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
        jmp fall                    ; we pulled SDA: nothing to compare, and isr says so (see sda_was_low)

sda_was_low:
        addi osr, 0
        bnz lost                    ; in a data bit. In the ninth it is the acknowledge
        ldi isr, 1                  ; a 0 goes by the comparison at fall too: bits 1:0 of isr stay other than 0
        addi r0, 1
next:   ld osr, [r0]                ; the next command; reads are below
        tsti osr, WRITE_MARK
        bnz nbit
        cmpi osr, REPEATED
        bz restart
        bn stop

; ------------------------------------------------------------------ one byte in, and our ACK or NACK
read:   tsti osr, 1
        ldi osr, 1                  ; bit 0: what a second look adds to a bit. Bit 15: the acknowledge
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
        tstp SDA, 1                 ; the second look
        bz bit_in
        or isr, osr
bit_in: waitt r3
bit_fall:
        waitp SCL, 0, to
        bz bit_fallen
        tstp SCL, 0
        bz bit_fall
bit_fallen:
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
        in SDA, msb
        waitt r3
ack_fall:
        waitp SCL, 0, to
        bz ack_fallen
        tstp SCL, 0
        bz ack_fall
ack_fallen:
        lo SCL
        hi SDA
        ld r4, [r0]
        tsti isr, 3
        bnz keep
        tsti r4, 1
        bnz lost                    ; we refused the byte and somebody else did not
keep:   shr isr, isr                ; without the two looks at the acknowledge
        shr isr, isr
        swap isr, isr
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
        tstp SDA, 1                 ; low before we release SCL: another controller sends a 0
        bnz released
        tstp SDA, 1
        bz lost
released:
        addi r0, 1
        ld osr, [r0]                ; ready before the other START. The last acknowledge left 1 in isr
        call release                ; r4 still holds PAUSE
        sync r4
early:  waitp SDA, 0, to            ; another controller may make the same START first
        bz start
        tstp SDA, 0
        bnz hold                    ; join it and watch for the fall of SCL
        jmp early                   ; a spike

nacked: ldi r4, NACK
        jmp stop_up
stop:   lo SDA
        call pause
        ldi r4, OK
stop_up:
        st r4, [RESULT]
        jal r7, stop_bus
        bnz finish

; ------------------------------------------------------------------ lost arbitration
; Lets go of both wires, waits for the STOP of the winner and runs the list again.
lost:   hi SCL                      ; SDA is released on every way here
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
        ld r5, [NCHUNK]
low1:   ld r4, [CHUNK]
        sync r4
low2:   tstp SDA, 0
        bz clocked                  ; SDA came up
        tstp SCL, 1
        bz clocked
        bndue low2
        djnz r5, low1

; UM10204 3.1.16: up to nine clocks, until the device lets go, and then a STOP. Once per list. A target that was
; receiving would take nine clocks as a byte of 0xFF, so the STOP comes as soon as SDA is free.
        ld r4, [RECOVERED]
        cmpi r4, 0
        bnz sda_stuck
        ldi r4, 1
        st r4, [RECOVERED]
        ldi r6, 9                   ; clocks left
pulse:  lo SCL
        call pause
        call release
        call pause
        tstp SDA, 1
        bnz try_stop                ; bnz: it is high
count:  djnz r6, pulse
try_stop:                           ; also after the ninth: a device lets go when SCL falls
        lo SCL
        call pause
        lo SDA
        call pause
        jal r7, stop_bus
        bnz free                    ; the STOP was made
        cmpi r6, 0
        bnz count
        jmp sda_stuck

; ------------------------------------------------------------------ subroutines
; Releases SCL and waits for it as long as a bit does, so that the stretch limit counts the same everywhere.
release:
        hi SCL
        sync r2
        waitp SCL, 1, to
        bnz up                      ; return before another controller can finish a repeated START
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
up:     ret

; Releases SCL and then SDA: a STOP. After it, bnz if SDA is high.
stop_bus:
        call release
        call pause
        hi SDA
        call pause                  ; the rise of SDA, and the bus free time
        tstp SDA, 1
        bnz stopped
        tstp SDA, 1
stopped:
        jr r7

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
