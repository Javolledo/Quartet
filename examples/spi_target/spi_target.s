; SPI sensor with 64 registers, modes 0 and 3. Line unit: see spi_target.v.
;
; A read has its first data bit half a clock of SCK after A0. This thread starts one clock before, with A1: it queues the
; registers of both values of A0 in one word, and the line unit picks. That is the race at `first`. All the rest is as
; short as it is so that the thread is back there in time after a transfer.
;
; Page:  +0..31   even registers, as the host reads them
;        +32..95  the pairs: both registers of each value of A5..A1 with their bits interleaved, the even one first. This
;                 goes to the wire. Twice, for both values of MS, because the seven bits that come first are the index.
;                 They come inverted, so that a read has a 0 on top: the pairs are in reverse order.
;        +96..    the variables below
; The odd registers for the host are at [ODD] from the even ones.
; Only this thread writes the registers: two of them share a word, so a second writer could undo a change. The host leaves
; its change in KEEP..REQUEST, and it is served between two transfers and between two bytes of a read.

.pin CS, ui5

.equ PAIRS, 32
.equ COPY, 32               ; from a pair to its copy for the other MS
.equ VARS, 96
.equ COUNT, 0               ; transfers of at least eight bits
.equ EVEN_LANE, 1           ; 0xAAAA
.equ ODD_LANE, 2            ; 0x5555
.equ ODD, 3
.equ READ_ONLY, 4           ; address of the even partner of WHO_AM_I. The odd one cannot be written
.equ KEEP, 5                ; change of the host: bits of the pair that stay,
.equ NEW, 6                 ; the new ones,
.equ PLAIN_AT, 7            ; the address of the register for the host,
.equ PLAIN, 8               ; its value,
.equ MIRROR, 10              ; address of a pair = this - address of its even register
.equ REQUEST, 9            ; and the address of the pair, written last. 0: nothing to do

.equ EV_RXF, 2
.equ IS_WRITE, 64           ; bits of the first word, all inverted
.equ SAME, 32
.equ ANY_PAGE, 0            ; 0 only for thread 0, whose page starts at address 0: it saves the instruction `own`

        ldi   r4, VARS
        own   r4, r4
        ldi   r2, 0                 ; transfers
; The host can start the thread in the middle of a select, whose bits would look like a command. So it waits until the
; select is high. Then it drops the word that came while the thread stood still.
        teste LU.EV1                ; an old one
        tstp  CS, 1
        bnz   fresh
        waite LU.EV1
fresh:  ld    r0, LU.RXD
        jmp   rest

last:   ld    r0, LU.RXD
end:    teste LU.EV0 | LU.EV1
        tstp  CS, 0
        bnz   first0 + ANY_PAGE * (first - first0)      ; the next one is here: no time for `idle`
        jmp   idle
; After a transfer. LU.EV0 says that bits came, and the old ones count no more: as early as possible, because those of the
; next transfer may be coming. Nor does a short select that came and went meanwhile. The number in r4 is also good as the
; time without news until a look at REQUEST: 96 clocks or more.
rest:   addi  r2, -1
counted:
        teste LU.EV0 | LU.EV1
        addi  r2, 1
        tstp  CS, 0
        bnz   first0 + ANY_PAGE * (first - first0)
        sync  r4
idle:   waite LU.EV0, to
        bnz   first0 + ANY_PAGE * (first - first0)

; Nothing came for a while, so there are six clocks of SCK to be at `first`. That is enough for half of a change: the
; registers change in the second half, and only if there are still no bits.
        st    r2, [r4+COUNT]
        ld    r0, [r4+REQUEST]
        or    r0, r0
        bz    look_again
        ld    r5, [r0]
        ld    r7, [r4+KEEP]
        and   r5, r7
        ld    r7, [r4+NEW]
        or    r5, r7
        teste LU.EV0, get
        bnz   first0 + ANY_PAGE * (first - first0)
        st    r5, [r0]
        st    r5, [r0+COPY]
        ld    r5, [r4+PLAIN]
        ld    r0, [r4+PLAIN_AT]
        st    r5, [r0]
        st    r7, [r4+REQUEST]      ; 0
look_again:
        sync  r4
        jmp   idle

; The race: from A1 to the first data bit. If the select rises before A1, what this queues is gone before the next one.
first:  waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD
        own   r1, r1
        ld    r3, [r1+PAIRS]
        st    r3, LU.TXD
        jmp   queued
first0: waite LU.RXF | LU.EV1, get
        ld    r1, LU.RXD            ; R/W, MS, A5..A1
        ld    r3, [r1+PAIRS]
        st    r3, LU.TXD
queued: cmpi  r7, EV_RXF
        bnz   rest                  ; with seven bits or less it is over
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD            ; A0, inverted
        cmpi  r7, EV_RXF
        bnz   cut
        tsti  r1, IS_WRITE
        bnz   write

; Reads. The line unit goes on in the lane of A0, so a register of the other lane moves one bit to it. The second byte has
; to be in the queue before the first one ends. After that, each byte waits for its turn in r3.
        tsti  r1, SAME
        bnz   same
        or    r0, r0
        bz    from_odd
        shl   r3, r3
        teste LU.EV1
        bnz   counted
        st    r3, LU.TXD
        addi  r2, 1
        st    r2, [r4+COUNT]
        addi  r1, -1
from_even:
        andi  r1, 31
        own   r1, r1
        ld    r3, [r1+PAIRS]
        jal   r6, queue
        ld    r3, [r1+PAIRS]
        shl   r3, r3
        addi  r1, -1                ; here, because the other half has more to do
        jal   r6, queue
        jmp   from_even
from_odd:
        addi  r1, -1
        andi  r1, 31
        own   r1, r1
        ld    r3, [r1+PAIRS]
        shr   r3, r3
        teste LU.EV1
        bnz   counted
        st    r3, LU.TXD
        addi  r2, 1
        st    r2, [r4+COUNT]
odd_loop:
        ld    r3, [r1+PAIRS]
        jal   r6, queue
        addi  r1, -1
        andi  r1, 31
        own   r1, r1
        ld    r3, [r1+PAIRS]
        shr   r3, r3
        jal   r6, queue
        jmp   odd_loop
same:   teste LU.EV1
        bnz   counted
        st    r3, LU.TXD
        addi  r2, 1
        st    r2, [r4+COUNT]
same_loop:
        ld    r3, [r1+PAIRS]
        jal   r6, queue
        jmp   same_loop

; The select rose around A0. A transfer of eight bits counts.
cut:    tsti  r7, EV_RXF
        bz    rest
        jmp   counted

; Nothing came for a while. A change of the host, as at `idle`. The select may rise right after the last look, and then
; the next transfer is on its way: so from there to `first` no instruction is without need.
no_byte:
        bnn   last                  ; the select rose
        ld    r0, [r4+REQUEST]
        or    r0, r0
        bz    queue
        teste LU.RXF | LU.EV1, get
        bnz   news
        ld    r5, [r0]
        ld    r7, [r4+KEEP]
        and   r5, r7
        ld    r7, [r4+NEW]
        or    r5, r7
        teste LU.RXF | LU.EV1, get
        bnz   news
        st    r5, [r0]
        st    r5, [r0+COPY]
        ld    r5, [r4+PLAIN]
        ld    r0, [r4+PLAIN_AT]
        st    r5, [r0]
        st    r7, [r4+REQUEST]      ; 0
; Waits for the end of a byte, and queues the one after the next.
queue:  sync  r4
        waite LU.RXF | LU.EV1, to, get
news:   cmpi  r7, EV_RXF
        bnz   no_byte
        ld    r0, LU.RXD
        teste LU.EV1                ; the usual end
        bnz   end
        st    r3, LU.TXD
        jr    r6

; Writes. RXD already has zeros between the bits. r3: where the host reads the even register. r6: what stays of the pair.
; r1 keeps SAME, r5 is the pair.
write:  not   r3, r1
        andi  r3, 31
        own   r3, r3
        ld    r5, [r4+MIRROR]
        sub   r5, r3
        ld    r6, [r5]
        teste LU.EV1
        bnz   counted
        or    r0, r0
        bnz   even
        ld    r0, [r4+READ_ONLY]
        cmp   r3, r0
        bz    skip
        ld    r0, [r4+EVEN_LANE]
        and   r6, r0
odd:    waite LU.RXF | LU.EV1, get
        ld    r0, LU.CRCH           ; the byte without zeros, until the next data bit
        cmpi  r7, EV_RXF
        bnz   odd_last
        ld    r7, LU.RXD
        or    r7, r6
        st    r7, [r5]
        st    r7, [r5+COPY]
        ld    r7, [r4+ODD]
        add   r3, r7
        st    r0, [r3]
        tsti  r1, SAME
        bnz   odd_same
next:   addi  r3, 1
        teste LU.EV1                ; half way between two bytes
        bnz   counted
        andi  r3, 31
        own   r3, r3
        ld    r5, [r4+MIRROR]
        sub   r5, r3
        ld    r6, [r5]

even:   ld    r0, [r4+ODD_LANE]
        and   r6, r0
        waite LU.RXF | LU.EV1, get
        ld    r0, LU.CRCH
        cmpi  r7, EV_RXF
        bnz   even_last
        ld    r7, LU.RXD
        shl   r7, r7
        or    r6, r7
        st    r6, [r5]
        st    r6, [r5+COPY]
        st    r0, [r3]
        teste LU.EV1
        bnz   counted
        tsti  r1, SAME
        bnz   even
        ld    r0, [r4+EVEN_LANE]
        and   r6, r0
        ld    r0, [r4+READ_ONLY]
        cmp   r3, r0
        bnz   odd
skip:   waite LU.RXF | LU.EV1, get
        ld    r0, LU.RXD
        cmpi  r7, EV_RXF
        bnz   counted
        tsti  r1, SAME
        bnz   skip
        jmp   next
odd_same:
        sub   r3, r7
        teste LU.EV1
        bnz   counted
        jmp   odd

; The select rose: alone, or right after a byte.
even_last:
        tsti  r7, EV_RXF
        bz    counted
        ld    r7, LU.RXD
        shl   r7, r7
        or    r6, r7
        st    r6, [r5]
        st    r6, [r5+COPY]
        st    r0, [r3]
        jmp   counted
odd_last:
        tsti  r7, EV_RXF
        bz    counted
        ld    r7, LU.RXD
        or    r7, r6
        st    r7, [r5]
        st    r7, [r5+COPY]
        ld    r7, [r4+ODD]
        add   r3, r7
        st    r0, [r3]
        jmp   counted
