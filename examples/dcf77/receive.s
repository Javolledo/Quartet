; DCF77, the side that takes the time: reads the pulses of a receiver module. A filter takes away what is shorter than
; 10 ms. Each pulse has to have a width and a place that the code allows, and anything else marks its minute as
; doubtful. A minute goes to the computer 1.5 s after its last pulse, half a second before the time that it tells.
.pin DATA, ui3
.equ MARK, 1            ; level of a pulse
.equ HEAD, 0            ; thread: minutes received
.equ TAIL, 1            ; computer: minutes taken
.equ TICK, 2            ; clocks of a tick. All the other times are ticks
.equ FILTER, 3          ; samples of a new level, less those of the old one, until it counts
.equ SHORTEST, 4        ; a pulse, and less is a disturbance
.equ ZERO_MAX, 5        ; the longest 0
.equ ONE_MIN, 6         ; the shortest 1
.equ ONE_MAX, 7         ; the longest 1
.equ SECOND_MIN, 8      ; from one pulse to the next
.equ SECOND_MAX, 9
.equ GAP_MIN, 10        ; from the last pulse of a minute to the first of the next one
.equ GAP_MAX, 11
.equ SILENCE, 12        ; from the last pulse until the minute is over
.equ OPEN, 13           ; thread: a minute is being received
.equ START, 14          ; thread: ticks from the last good pulse to this one
.equ LOST, 15           ; thread: minutes without room in the ring
.equ NOW, 16            ; thread: time of this pulse, two words
.equ BITS, 24           ; thread: what the ring gets: four words, each with its last bit on top,
.equ COUNT, 28          ;   the number of pulses,
.equ FLAGS, 29          ;   what was wrong,
.equ TIME, 30           ;   and the time of the last pulse, two words
.equ RING, 128          ; 16 minutes of eight words
.equ SIZE, 16
.equ MOST, 60           ; pulses of the longest minute
.equ NOISE, 1           ; flags: a pulse too short, or where none belongs
.equ WIDTH, 2           ; a pulse that is neither 0 nor 1
.equ EXTRA, 4           ; too many pulses

; r0 tick, r1 filter, r2 ticks since the last good pulse, r4 pulses of this minute, r5 return, r7 bits
        ld r0, [TICK]           ;@ r0 = 300..32767
        ldi r1, 0
        ldi r2, 0
        addi r2, -1             ; no pulse yet
        ldi r4, 0
        st r4, [OPEN]
        st r4, [FLAGS]
        sync r0

low:    call sample
        ld r3, [FILTER]
        cmp r1, r3
        bz rise
        call over
        jmp low
rise:   now r3
        nowh r5
        st r3, [NOW]
        st r5, [NOW+1]
        ld r3, [GAP_MAX]
        cmp r3, r2
        bnn near
        mov r2, r3              ; longer than any gap is enough, and leaves room to count the width
        addi r2, 1
near:   st r2, [START]
high:   call sample
        cmpi r1, 0
        bz fall
        ld r3, [OPEN]
        cmpi r3, 0
        bz high
        ld r3, [SILENCE]
        cmp r2, r3
        bn high
        ld r3, [FLAGS]          ; stuck
        ldi r5, WIDTH
        or r3, r5
        st r3, [FLAGS]
        call over
        jmp high

fall:   mov r3, r2
        ld r5, [START]
        sub r3, r5              ; the width
        ld r5, [SHORTEST]
        cmp r3, r5
        bn noise
        ld r5, [START]          ; the place
        ld r6, [SECOND_MIN]
        cmp r5, r6
        bn noise
        ld r6, [SECOND_MAX]
        cmp r6, r5
        bnn second
        ld r6, [GAP_MIN]
        cmp r5, r6
        bn noise
        mov r2, r3              ; from here on the time counts from this pulse
        ldi r4, 0
        st r4, [FLAGS]
        ld r6, [GAP_MAX]
        cmp r6, r5
        bn low                  ; too long ago: it is only a start to look for the next gap
        ldi r5, 1
        st r5, [OPEN]
        jmp bit
second: mov r2, r3
        ld r5, [OPEN]
        cmpi r5, 0
        bz low
bit:    ld r5, [NOW]
        st r5, [TIME]
        ld r5, [NOW+1]
        st r5, [TIME+1]
        cmpi r4, MOST
        bz many
        shr r7, r7
        ld r5, [ONE_MIN]
        cmp r3, r5
        bn zero
        li r5, 0x8000
        or r7, r5
        ld r5, [ONE_MAX]
        cmp r5, r3
        bnn good
        jmp bad
zero:   ld r5, [ZERO_MAX]
        cmp r5, r3
        bnn good
bad:    ld r3, [FLAGS]
        ldi r5, WIDTH
        or r3, r5
        st r3, [FLAGS]
good:   mov r3, r4
        shr r3, r3
        shr r3, r3
        shr r3, r3
        shr r3, r3
        addi r3, BITS
        own r3, r3
        st r7, [r3]
        addi r4, 1
        jmp low
many:   ld r3, [FLAGS]
        ldi r5, EXTRA
        or r3, r5
        st r3, [FLAGS]
        jmp low
noise:  ld r3, [FLAGS]
        ldi r5, NOISE
        or r3, r5
        st r3, [FLAGS]
        jmp low

; The minute is over when no pulse has come for so long
over:   ld r3, [OPEN]
        cmpi r3, 0
        bz back
        ld r3, [SILENCE]
        cmp r2, r3
        bn back
        ldi r3, 0
        st r3, [OPEN]
        st r4, [COUNT]
        ld r6, [TAIL]
        ld r3, [HEAD]
        sub r3, r6
        cmpi r3, SIZE
        bz full
        ld r3, [HEAD]
        shl r3, r3
        shl r3, r3
        shl r3, r3
        andi r3, 0x78
        addi r3, -RING          ; own takes the low byte, which is now RING + 8 * index
        own r3, r3
        ld r6, [BITS]
        st r6, [r3]
        ld r6, [BITS+1]
        st r6, [r3+1]
        ld r6, [BITS+2]
        st r6, [r3+2]
        ld r6, [BITS+3]
        st r6, [r3+3]
        ld r6, [COUNT]
        st r6, [r3+4]
        ld r6, [FLAGS]
        st r6, [r3+5]
        ld r6, [TIME]
        st r6, [r3+6]
        ld r6, [TIME+1]
        st r6, [r3+7]
        ld r3, [HEAD]
        addi r3, 1
        st r3, [HEAD]
        notify 1
        ret
full:   ld r3, [LOST]
        addi r3, 1
        st r3, [LOST]
        ret
back:   ret

; One tick and one sample
sample: waitt r0
        addi r2, 1
        bnz count
        addi r2, -1             ; it stays at the top
count:  tstp DATA, MARK
        bnz pulse               ; bnz: it has the level of a pulse
        cmpi r1, 0
        bz none
        addi r1, -1
none:   ret
pulse:  ld r3, [FILTER]
        cmp r1, r3
        bz none
        addi r1, 1
        ret
