; SWIM, the debug wire of STM8, in low speed: a bit is 2.75 us, low for 0.2 us (a 1) or 2 us (a 0). The programmer. One
; order of the host is the activation, a communication reset, or frames to send (each one with the acknowledge of the
; device) and then bytes to read. What has a wrong parity or no acknowledge goes once more. Open drain.
.pin   SWIM, uio0
.equ DONE, 0            ; thread: orders finished
.equ STATUS, 1          ; thread: 0 good, 1 not acknowledged, 2 no answer, 3 wrong parity
.equ KIND, 2            ; host: FRAMES, ACTIVATE or RESET
.equ SENDS, 3           ; host: frames
.equ READS, 4           ; host: bytes to read
.equ SYNC, 5            ; thread: clocks of the synchronization frame that was read
.equ LOW0, 7
.equ LOW1, 8
.equ REST0, 9           ; a bit without its low part
.equ REST1, 10
.equ SAMPLE, 11         ; from the fall to the sample
.equ LEAD, 12           ; before a frame
.equ PATIENCE, 13       ; for an answer
.equ ACT, 14            ; low time of the activation
.equ HALF_MS, 15        ; half a period of 1 kHz
.equ RESETLOW, 16       ; 128 periods of the SWIM clock
.equ TRIES, 18          ; how many frames of an order may go out, or come in, once more
.equ LEFT, 19           ; thread: what is left of them
.equ FRAMES, 32         ; host: two words each, the bits from the highest place down and their number
.equ BYTES, 64          ; what was read: header, 8 bits and parity

        hi SWIM
; r3 address, r4 count
host:   waite MAIL0             ;! old MAIL0: host order given before start must run (coded_family.py:31)
        ldi r0, 0
        st r0, [STATUS]
        ld r0, [TRIES]
        st r0, [LEFT]
        ld r0, [KIND]
        cmpi r0, 1
        bz activate
        cmpi r0, 2
        bz reset
        ld r4, [SENDS]
        ldi r3, FRAMES
        own r3, r3
frame:  or r4, r4
        bz reads
        ld r1, [r3]
        ld r2, [r3+1]
        call send
        call getbit             ; the acknowledge
        tsti r7, 1
        bz nack
        addi r3, 2
        addi r4, -1
        jmp frame
nack:   call again              ; a parity error, or the device is not ready yet: the same frame
        bnz frame
        ldi r0, 1
        jmp failed
reads:  ld r4, [READS]
        ldi r3, BYTES
        own r3, r3
byte:   or r4, r4
        bz done
        ldi r7, 0
        ldi r2, 10
bits:   call getbit
        djnz r2, bits
        st r7, [r3]
        ldi r1, 0
        ldi r2, 1
        par r0, r7              ; the header is 1 and the rest even
        bz wrong
        ldih r1, 0x80           ; acknowledge
        call send
        addi r3, 1
        addi r4, -1
        jmp byte
wrong:  call send               ; not acknowledged: the device sends it once more
        call again
        bnz byte
        ldi r0, 3
        jmp failed
dead:   ldi r0, 2
failed: st r0, [STATUS]
done:   ld r0, [DONE]
        addi r0, 1
        st r0, [DONE]
        jmp host

activate:
        ld r0, [LEAD]
        sync r0
        lo SWIM, t
        ld r0, [ACT]
        waitt r0
        hi SWIM, t
        ld r6, [HALF_MS]
        ldi r4, 2               ; 1 kHz and 2 kHz
freq:   ldi r2, 4
pulse:  waitt r6
        lo SWIM, t
        waitt r6
        hi SWIM, t
        djnz r2, pulse
        shr r6, r6
        djnz r4, freq
        waitt r6
        jmp synced
reset:  ld r0, [LEAD]
        sync r0
        lo SWIM, t
        ld r0, [RESETLOW]
        waitt r0
        hi SWIM, t
        waitt r0
synced: ld r0, [PATIENCE]       ; the synchronization frame of the device
        sync r0
        waitp SWIM, 1, to
        waitp SWIM, 0, to
        bz dead
        now r1
        waitp SWIM, 1
        now r0
        sub r0, r1
        st r0, [SYNC]
        jmp done

again:  ld r0, [LEFT]
        addi r0, -1
        st r0, [LEFT]
        ret

getbit: ld r0, [PATIENCE]
        sync r0
        waitp SWIM, 1, to
        waitp SWIM, 0, to
        bz dead
        ld r0, [SAMPLE]
        sync r0
        waitt r0
        in SWIM, msb
        ret

; r2 bits of r1, the highest first. Returns when the last one is released
send:   ld r0, [LEAD]
        sync r0
sbit:   ld r6, [LOW0]
        ld r0, [REST0]
        or r1, r1
        bnn low
        ld r6, [LOW1]
        ld r0, [REST1]
low:    lo SWIM, t
        waitt r6
        hi SWIM, t
        waitt r0
        add r1, r1
        djnz r2, sbit
        ret
