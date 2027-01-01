; EM4305 tag: answers a reader alone. Every time is counted in periods of the field, as the tag does.
.pin COIL, uio2         ; the field as a clock. It stands still while the field is off
.pin MOD, uo0           ; 1: the load modulator is on
.equ TMONO, 0           ; host: clocks without an edge that are a field stop
.equ DARK, 1            ; host: how many TMONO without an edge switch the tag off
.equ T_UP, 2            ; host: periods from the field to the default read
.equ T_PP, 3            ; host: periods from a command to its answer, and the same for a write and for protect
.equ T_WRITE, 4         ; these two less TAIL
.equ T_PROTECT, 5
.equ COUNT, 6           ; thread: commands answered so far, each with a record
.equ TAIL, 80           ; periods from the end of the programming to its answer, more than half of the longest bit
.equ LEFT, 8            ; own
.equ HALF, 9            ; periods of half a bit, the same less Delayed ON, and Delayed ON
.equ AHEAD, 10
.equ DELAY, 11
.equ BIPHASE, 12
.equ END, 13            ; last half word of the default read
.equ AT, 14
.equ LOGIN, 15
.equ COMMAND, 16
.equ ADDRESS, 17
.equ BAD, 18
.equ COLUMN, 19
.equ ROW, 20
.equ ODD, 21
.equ PATTERN, 22
.equ MERGED, 23         ; new protection word
.equ LOW, 24            ; argument
.equ HIGH, 25
.equ BYTES, 26          ; the five rows, in the high byte
.equ EEPROM, 32         ; 16 words, the low half first
.equ RECORDS, 128       ; 16 of 4 words: command | answer << 8, address, low, high
.equ CONFIG, EEPROM + 8
.equ PROTECTION, EEPROM + 28

.equ DO_LOGIN, 0xC0     ; command code and its parity, first bit in bit 4
.equ DO_WRITE, 0xA0
.equ DO_READ, 0x90
.equ DO_PROTECT, 0x30
.equ DO_DISABLE, 0x50
.equ GOOD, 0x50         ; 00001010, first bit in bit 0
.equ ERROR, 0x80        ; 00000001
.equ READ_LOGIN, 0x04   ; bits of the high half of the configuration word
.equ WRITE_LOGIN, 0x10
.equ DISABLE, 0x80
.equ RTF, 0x01          ; and of its high byte
.equ PIGEON, 0x04

; r2 is TMONO for ever, r3 level of MOD, r5 caller of `clocks`, r4 of what calls it, r6 of what calls that.
; Between two calls of `clocks` there is less than one period of the field, 100 instructions at 150 kHz.
        ldi r0, 0
        st r0, [COUNT]
off:    lo MOD
        ld r2, [TMONO]
        ldi r0, 0
        st r0, [LOGIN]
        waitp COIL, 0
        waitp COIL, 1
        sync r2
        jal r6, config
        ld r1, [T_UP]
        ld r0, [HALF]
        sub r1, r0
        call clocks
        bz off
        ldi r3, 0

; Default read, from word 5
default:
        ld r0, [CONFIG + 1]
        swap r0, r0
        tsti r0, RTF
        bnz silent
        ldi r0, 10
turn:   st r0, [AT]
        addi r0, EEPROM
        own r0, r0
        ld r0, [r0]
        ldi r7, 16
        jal r6, emit
        ld r1, [CONFIG + 1]
        swap r1, r1
        ld r0, [AT]
        addi r0, 1
        tsti r1, PIGEON
        bz plain
        cmpi r0, 13             ; pigeon: words 5, and the low halves of 6 and 7
        bnz plain
        ldi r0, 14
plain:  ld r1, [END]
        cmp r1, r0
        bnn turn
        ldi r0, 10
        jmp turn
silent: ld r1, [HALF]
        call clocks
        bz stop
        lo MOD
quiet:  ldi r1, 255
        call clocks
        bnz quiet

; A field stop: a command begins with a 0
stop:   lo MOD
        call resume
        ldi r0, 0
        ldi r3, 1
        jal r4, bits
        ldi r3, 0
        cmpi r0, 0
        bnz default
        st r0, [BAD]
        st r0, [ADDRESS]
        st r0, [LOW]
        st r0, [HIGH]
        ldi r3, 4
        jal r4, bits
        ldi r3, 0
        swap r0, r0
        st r0, [COMMAND]
        cmpi r0, DO_READ
        bz address
        cmpi r0, DO_WRITE
        bz address
        cmpi r0, DO_LOGIN
        bz data
        cmpi r0, DO_PROTECT
        bz data
        cmpi r0, DO_DISABLE
        bnz default             ; not a command: no message

data:   ldi r0, 0
        st r0, [COLUMN]
        st r0, [ROW]
row:    ldi r0, 0
        ldi r3, 8
        jal r4, bits
        ld r7, [COLUMN]
        xor r7, r0
        st r7, [COLUMN]
        ld r3, [ROW]
        addi r3, BYTES
        own r3, r3
        st r0, [r3]
        par r7, r0
        st r7, [ODD]
        ldi r0, 0
        ldi r3, 1
        jal r4, bits
        par r0, r0              ; the ninth bit: 0 or 1
        ld r7, [ROW]
        cmpi r7, 4
        bz last
        addi r7, 1
        st r7, [ROW]
        ld r7, [ODD]
        xor r0, r7
        ld r7, [BAD]
        or r7, r0
        st r7, [BAD]
        jmp row
last:   ld r7, [BAD]
        or r7, r0               ; the last one is always 0
        ld r0, [COLUMN]
        or r7, r0
        st r7, [BAD]
        ld r0, [BYTES]
        swap r0, r0
        ld r7, [BYTES + 1]
        or r0, r7
        st r0, [LOW]
        ld r0, [BYTES + 2]
        swap r0, r0
        ld r7, [BYTES + 3]
        or r0, r7
        st r0, [HIGH]
        jmp run

address:
        ldi r0, 0
        ldi r3, 7
        jal r4, bits
        swap r0, r0
        shr r0, r0
        par r7, r0
        st r7, [BAD]
        andi r0, 0x3F
        st r0, [ADDRESS]
        ld r7, [COMMAND]
        cmpi r7, DO_WRITE
        bz data
        jmp run

; What the configuration word means. MOD has to be low: uses r3
config: ld r0, [CONFIG]
        mov r1, r0
        andi r1, 0x3F
        addi r1, 1
        st r1, [HALF]
        ldi r3, 0
        mov r7, r0
        swap r7, r7
        andi r7, 0x30
        cmpi r7, 0x10           ; co12: a quarter of a bit
        bnz eighth
        ldi r3, 16
        cmpi r1, 20             ; RF/40 has values of its own
        bz delayed
        shr r3, r1
        jmp delayed
eighth: cmpi r7, 0x20           ; co13: an eighth
        bnz delayed
        ldi r3, 8
        cmpi r1, 20
        bz delayed
        shr r3, r1
        shr r3, r3
delayed:
        st r3, [DELAY]
        sub r1, r3
        st r1, [AHEAD]
        mov r1, r0
        andi r1, 0x80           ; co7: bi-phase
        st r1, [BIPHASE]
        ld r7, [CONFIG + 1]
        ldi r1, 14
        swap r3, r7
        tsti r3, PIGEON
        bnz ending
        andi r7, 3              ; co17:14, the last word
        shl r7, r7
        shl r7, r7
        shl r7, r7
        swap r0, r0
        andi r0, 0xC0
        ror4 r0, r0
        shr r0, r0
        mov r1, r7
        or r1, r0
        addi r1, 1
ending: st r1, [END]
        jr r6

; Sends the low r7 bits of r0, the lowest first, one half bit behind: each part waits for the end of the one before.
emit:   st r7, [LEFT]
part:   ld r7, [BIPHASE]
        cmpi r7, 0
        ldi r7, 1
        bnz biphase
        mov r3, r0              ; Manchester: a 1 is high and then low
        andi r3, 1
        jal r4, half
        ldi r7, 1
        xor r3, r7
        jal r4, half
        jmp done
biphase:
        xor r3, r7              ; a transition at the start of each bit, and one in the middle of a 0
        jal r4, half
        tsti r0, 1
        bnz hold
        ldi r7, 1
        xor r3, r7
hold:   jal r4, half
done:   shr r0, r0
        ld r7, [LEFT]
        addi r7, -1
        st r7, [LEFT]
        bnz part
        jr r6

; The half bit before ends and one of level r3 begins. A rise comes DELAY earlier.
half:   ld r1, [AHEAD]
        call clocks
        bz stop
        cmpi r3, 0
        bz wait
        hi MOD
wait:   ld r1, [DELAY]
        cmpi r1, 0
        bz level
        call clocks
        bz stop
level:  cmpi r3, 0
        bz low
        hi MOD
        jr r4
low:    lo MOD
        jr r4

; Receives r3 bits into r0, from the top. A 1 is 32 periods of field, a 0 a field stop before they end.
bits:   ldi r1, 16
        call clocks
        bz zero
        hi MOD
        ldi r1, 16
        call clocks
        bz zero
        lo MOD
        shr r0, r0
        ldi r7, 0
        ldih r7, 0x80
        or r0, r7
        jmp got
zero:   lo MOD
        call resume
        shr r0, r0
got:    djnz r3, bits
        jr r4

; Waits r1 periods. z: the field stopped before they ended.
clocks: waitp COIL, 0, to
        bz gone
        waitp COIL, 1, to
        bz gone
        sync r2
        djnz r1, clocks
gone:   ret

; Waits for the field to come back. If it takes too long the tag has no power any more.
resume: ld r7, [DARK]
still:  sync r2
        waitp COIL, 0, to
        bz dark
        waitp COIL, 1, to
        bnz back
dark:   djnz r7, still
        jmp off
back:   sync r2
        ret

; Jumps reach 256 words
stopped:
        jmp stop
resting:
        jmp default

; The command is complete. r0 argument, r1 high half of the configuration, r3 the login, r7 protection
run:    ld r0, [BAD]
        cmpi r0, 0
        bnz refuse
        ld r0, [ADDRESS]
        cmpi r0, 16
        bnn refuse
        ld r1, [CONFIG + 1]
        ld r3, [LOGIN]
        ld r7, [COMMAND]
        cmpi r7, DO_READ
        bz read
        cmpi r7, DO_LOGIN
        bz login
        cmpi r7, DO_DISABLE
        bz disable
        cmpi r3, 1
        bz allowed
        tsti r1, WRITE_LOGIN
        bnz refuse
        cmpi r0, 2              ; a new password needs the old one
        bz refuse
allowed:
        ld r1, [PROTECTION]     ; the word that is not active is 0
        ld r3, [PROTECTION + 2]
        or r1, r3
        cmpi r7, DO_PROTECT
        bz protect
        cmpi r0, 1
        bz refuse
        cmpi r0, 14
        bnn refuse
        mov r7, r0              ; its protection bit
        addi r7, 1
        shl r1, r1
shift:  shr r1, r1
        djnz r7, shift
        tsti r1, 1
        bnz refuse
        ld r1, [T_WRITE]
        call clocks
        bz stopped
        ld r0, [ADDRESS]
        shl r0, r0
        addi r0, EEPROM
        own r0, r0
        ld r7, [LOW]
        st r7, [r0]
        ld r7, [HIGH]
        st r7, [r0+1]
        jal r6, config          ; the answer already goes with a new configuration
        jmp programmed
protect:
        ld r0, [LOW]
        or r0, r1               ; a bit that is 1 stays 1
        ldi r7, 0
        ldih r7, 0x80           ; the status bit: this word is the active one
        or r0, r7
        shl r1, r1              ; n: bit 14, the protection protects itself
        bn refuse
        st r0, [MERGED]
        ld r1, [T_PROTECT]
        call clocks
        bz stopped
        ld r0, [MERGED]
        ldi r1, 0
        ld r7, [PROTECTION]
        cmpi r7, 0
        bz first
        st r0, [PROTECTION + 2]
        st r1, [PROTECTION]
        jmp programmed
first:  st r0, [PROTECTION]
        st r1, [PROTECTION + 2]
programmed:
        ldi r1, TAIL
        jmp good
login:  ld r0, [LOW]
        ld r7, [EEPROM + 4]
        cmp r0, r7
        bnz refuse
        ld r0, [HIGH]
        ld r7, [EEPROM + 5]
        cmp r0, r7
        bnz refuse
        ldi r0, 1
        st r0, [LOGIN]
        jmp accept
disable:
        tsti r1, DISABLE
        bz refuse
        ld r0, [LOW]
        ld r7, [HIGH]
        and r0, r7
        addi r0, 1
        bnz refuse
        st r0, [PATTERN]
        jal r4, record
dead:   ldi r1, 255             ; until the field goes away
        call clocks
        bnz dead
        call resume
        jmp dead
read:   cmpi r0, 2              ; nobody reads the password
        bz refuse
        cmpi r0, 2
        bn accept
        tsti r1, READ_LOGIN
        bz accept
        cmpi r3, 1
        bz accept
refuse: ldi r0, ERROR
        ld r1, [T_PP]
        jmp answer
accept: ld r1, [T_PP]
good:   ldi r0, GOOD
answer: st r0, [PATTERN]
        ld r7, [HALF]           ; the first half bit waits for one before it
        sub r1, r7
        call clocks
        bz stopped
        ldi r3, 0
        ld r0, [PATTERN]
        ldi r7, 8
        jal r6, emit
        jal r4, record
        ld r0, [PATTERN]
        cmpi r0, GOOD
        bnz resting
        ld r0, [COMMAND]
        cmpi r0, DO_READ
        bnz resting
        ldi r0, 0
        st r0, [COLUMN]
        st r0, [ROW]
byte:   ld r7, [ROW]
        ld r0, [ADDRESS]
        shl r0, r0
        tsti r7, 2
        bz lower
        addi r0, 1
lower:  addi r0, EEPROM
        own r0, r0
        ld r0, [r0]
        tsti r7, 1
        bz even
        swap r0, r0
even:   andi r0, 0xFF
        ld r1, [COLUMN]
        xor r1, r0
        st r1, [COLUMN]
        addi r7, 1
        st r7, [ROW]
        par r7, r0
        swap r7, r7
        or r0, r7
        ldi r7, 9
        jal r6, emit
        ld r7, [ROW]
        cmpi r7, 4
        bnz byte
        ld r0, [COLUMN]
        ldi r7, 9
        jal r6, emit
        jmp resting

; One record for the host
record: ld r7, [COUNT]
        mov r0, r7
        addi r7, 1
        andi r0, 15
        shl r0, r0
        shl r0, r0
        ldi r1, RECORDS
        add r0, r1
        own r0, r0
        ld r1, [PATTERN]
        swap r1, r1
        ld r5, [COMMAND]
        or r1, r5
        st r1, [r0]
        ld r1, [ADDRESS]
        st r1, [r0+1]
        ld r1, [LOW]
        st r1, [r0+2]
        ld r1, [HIGH]
        st r1, [r0+3]
        st r7, [COUNT]
        jr r4
