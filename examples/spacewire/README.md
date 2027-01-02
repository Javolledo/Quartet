# SpaceWire

One full-duplex link at **10 Mbit/s** on a 60 MHz chip. It starts and
restarts on its own. The pins are digital. Use external differential
receivers and drivers. Pin order is Data in, Strobe in, Data out, Strobe out.

```python
from quartet.board import Board
from quartet.link import Link
import spacewire

def example(transfer):
    host = Link(transfer)
    board = Board()
    port = spacewire.add(board, pins=("ui3", "ui4", "uio0", "uio1"))
    board.plan().apply(host)
    wire = spacewire.Link(host, port)
    wire.send_packet(b"\x20hello")
    wire.time_code(0x41)
    return wire
```

Use one driver per load. Poll `wire.state()` for `Run`. `send_packet(data, eep=False)`
returns when queued. It drains incoming data during long sends.
Poll `packets()` for a list of (bytes, eep) pairs. The driver keeps unfinished
packets in host memory and drops empty packets. Packet length is limited by
host memory. A host timeout can leave part of a packet queued. Reload before
sending a different packet.

`errors()` gives a count modulo 65536 and the last cause. Read again if a
fault arrived during the two-word read. `time_code()` gives the latest
received byte with both flags, or None before the first. Later codes replace
earlier ones. The host supplies the time. There is no tick validation.

## Resources

4 threads, 2 line units, 15 + 12 LUTs. 451 program words and 670 data words
reserved out of 1024 each.

| Thread | Program | Data | Job |
|---|---:|---:|---|
| 0 | 125 | 16 + 128 | Capture FIFO, NULL latch and TX length table |
| 1 | 194 | 256 | Link states, checks and receive ring |
| 2 | 47 | 14 | Shared counters, TX handoff and NULL fill |
| 3 | 85 | 256 | Send ring, time codes and flow control |

Parity covers the previous payload and the next flag. RX waits for both
following bits before delivering a word. The first idle NULL sets a latch.
Further NULLs with parity zero cost no FIFO space. Thread 0 checks the last
slot of the next 16 before entering that block. The reader frees slots in
order. A busy last slot stops capture before any unread word is replaced.

TX sends an FCT, EOP or EEP together with the following NULL in 12 bits.
The shortest word is now an eight-bit NULL. That gives the sender
8 × 6 / 4 = 12 instructions. Its longest path between writes takes 12,
including the wait instruction when the buffer is free. The next word
can start on time even when the host has nothing ready.

A grant counts on the fourth edge of its FCT. Each grant adds eight places.
At most 56 are outstanding and at most 255 are stored or promised. The last
place is for EEP after an error. With no host reads the first 31 grants
allow 248 characters, including packet ends. Drain the ring to give the
link room for a new grant after a fault.

## Measured on the model

One 1024-byte packet per active direction. Decimal kB/s from the first host
call or peer queue to the last completion, including SPI and ring stalls.
Duplex uses the same elapsed time for both. The endpoints are delivery to
the host and receipt of the terminator at the node.

| SPI | Receive | Send | Both, each |
|---|---:|---:|---:|
| 8 MHz | 452.2 | 366.2 | 217.7 |
| 10 MHz | 558.1 | 381.4 | 261.5 |

Use **10 Mbit/s** for continuous operation in both directions. Even a train
of four-bit controls gives thread 0 96 instructions per 16 words. Capture
takes 88. The receive thread handles a time code in 19 instructions out of
21. Packet data can stall on credit. The host port sets a lower payload
limit than the line rate.

With a 12 Mbit/s peer, 1 ns jitter and 3 ns skew, the busy-host test moves
2048 bytes each way, wrapping both rings eight times. This is extra margin
for packets. At 12 Mbit/s continuous time codes give only 17.5 instructions
each. They consume no credit, so a fast peer can still exhaust the FIFO.

## Faults and limits

Parity, disconnect, escape and credit errors trigger a restart. The
disconnect timer counts 51 clocks (850 ns) from the last transition.
The receiver ends any open packet with EEP. The sender drops the rest
of a packet it had begun to schedule. A packet already handed over when the
link fails can be lost whole, and nothing tells the host which one.

After a parity error or a disconnect the chip is silent within 5 µs, also
under full traffic. Characters that came before the error are still
delivered. An escape or credit error waits for its turn behind at most 56
characters, so it can take 80 µs. An FCT too many that waits there while the
chip sends can find its credit already used, and then it is accepted.
The link restarts after the last waiting character, so the silence can be
longer than the 20 µs of an idle link. The retry timers count 384 and
768 clocks plus software overhead.

The tests also force two local losses. A flood of time codes at 15 Mbit/s
reports `fifo`. A jump to 40 Mbit/s mid-packet reports `rxd` and sets
ERR2 bit 0. Only the host can clear that hardware flag. Reduce the peer
rate, wait for ErrorReset and call `clear_overrun()` to resume. Both tests
check the EEP and the first packet after recovery.

[ECSS-E-ST-50-12C, July 2008](https://ecss.nl/wp-content/uploads/standards/ecss-e/ECSS-E-ST-50-12C31July2008.pdf),
clauses 6 to 8. This is a link experiment. Already queued words and the
NULL after short controls can delay a higher priority character. The
receiver checks credit when processing the FIFO. An early character can
still pass if credit changes while it waits. No electrical or conformance test.

Missing from the standard:

- Search for the first NULL bit by bit (8.5.3.2). The chip expects it to start
  with the first bit after its receiver is on, and restarts if not. A peer that
  follows the state machine connects from any of 32 start times, with 0 to 2
  restarts. One that sends NULLs for ever and never restarts may not connect.
- Link Disabled, Link Start and AutoStart (8.6). The link always starts.
- A time code given while the link is down goes out after the restart, late.
  A second one raises `TimeoutError`.

## Tests

The independent node drives the input pair. Its checker watches the output
pair during startup and traffic. The model also checks early characters,
clock offsets, slow credit, fault recovery and both overloads. RTL runs
the wire checks, an error before the start and the full-ring credit test. Run from the repository root.

`faults_in_traffic` puts five kinds of error at random times into packets that
go both ways. `faults_before_start` puts them into ErrorWait, where the chip has
to start its delays again. Both were written after a review, which found that
the first version went on sending for 50 µs and that no test noticed it.

ErrorReset takes longer than the 6.4 µs of the standard (7.22 at most) if received characters are still waiting for
the program: 28 clocks for each, 16 µs after an error in a stream at 10 Mbit/s. ErrorWait always has its 12.8 µs.

The standard gives no limit for the reaction to an error. The checker uses
2 µs by default. The tests with faults allow 5 µs, and `STRICT=1` shows
which ones need more than 2.

```sh
p=examples/spacewire
.venv/bin/python -B verif/bench/run.py "$p"
CHIP=rtl .venv/bin/python -B verif/bench/run.py "$p"
RATES=1 STREAM=12 SWEEP=12 SEEDS=14 STORM=10 .venv/bin/python -B verif/bench/run.py "$p"
for v in ds_rx ds_tx; do
    PYTHONPATH=sw .venv/bin/python -B -m quartet.fabric "$p/$v.v" --report --prove --spoil
done
```
