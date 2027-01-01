"""SpaceWire (ECSS-E-ST-50-12C) full-duplex link node and protocol checker.

Wires are named from the chip's perspective:
  - d_in, s_in:   driven by the test-bench Node, read by the chip.
  - d_out, s_out: driven by the chip, read by the test-bench Node.
"""
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First

from common import Timebase, delay

# ECSS-E-ST-50-12C §7.3 (Figure 7-2) 2-bit control codes in wire transmission order.
CTRL_FCT = (0, 0)
CTRL_EOP = (0, 1)
CTRL_EEP = (1, 0)
CTRL_ESC = (1, 1)

CTRL_NAMES = {
    CTRL_FCT: "FCT",
    CTRL_EOP: "EOP",
    CTRL_EEP: "EEP",
    CTRL_ESC: "ESC",
}

# ECSS-E-ST-50-12C timing and flow-control limits (nanoseconds).
INIT_MBPS = 10.0
MIN_INIT_BIT_NS = 1000.0 / 11.0      # 10 Mb/s + 10 % (§6.6.5)
MAX_INIT_BIT_NS = 1000.0 / 9.0       # 10 Mb/s - 10 % (§6.6.5)
MAX_RUN_BIT_NS = 1000.0 / 2.0        # 2 Mb/s minimum (§6.6.1)
ERROR_RESET_NS = 6400.0              # 5.82..7.22 us (§8.5.2.2)
ERROR_WAIT_NS = 12800.0              # 11.64..14.33 us (§8.5.2.3)
MIN_ERROR_RESET_NS = 5820.0
MAX_ERROR_RESET_NS = 7220.0
MIN_ERROR_WAIT_NS = 11640.0
MIN_SILENCE_NS = MIN_ERROR_RESET_NS + MIN_ERROR_WAIT_NS  # 17.46 us
START_TIMEOUT_NS = 12800.0           # 11.64..14.33 us (§8.5.2.5, §8.5.2.6)
MAX_START_TIMEOUT_NS = 14330.0
MAX_LINE_RESET_NS = 555.0            # Strobe and Data go low one after the other (§8.11.1)
DISCONNECT_NS = 850.0                # 727..1000 ns (§8.5.3.7.2)
MIN_DISCONNECT_NS = 727.0
MAX_DISCONNECT_NS = 1000.0
CREDIT_PER_FCT = 8                   # §8.3
MAX_CREDIT = 56                      # 7 FCTs (§8.3)


class State(Enum):
    ERROR_RESET = "ErrorReset"
    ERROR_WAIT = "ErrorWait"
    READY = "Ready"
    STARTED = "Started"
    CONNECTING = "Connecting"
    RUN = "Run"


class Packet(NamedTuple):
    data: bytes
    end: str   # "EOP" or "EEP"


class TimeCode(NamedTuple):
    value: int  # 6-bit time count (T0..T5)
    flags: int  # 2-bit control flags (T6..T7)


@dataclass
class NodeConfig:
    init_mbps: float = INIT_MBPS
    run_mbps: float = INIT_MBPS
    ppm: float = 0.0
    jitter_ns: float = 0.0
    skew_ns: float = 0.0             # Strobe delay relative to Data; negative delays Data
    fct_delay_ns: float = 0.0        # Minimum interval between granting FCTs
    rx_credit_max: int = MAX_CREDIT  # Outstanding RX credit cap (0..56, multiple of 8)
    link_start: bool = True
    auto_start: bool = True
    link_disabled: bool = False
    disconnect_ns: float = DISCONNECT_NS
    error_reset_ns: float = ERROR_RESET_NS
    error_wait_ns: float = ERROR_WAIT_NS
    timeout_ns: float = START_TIMEOUT_NS
    ignore_errors: bool = False      # Fault hook: go on, or start, despite peer errors
    line_reset_ns: float | None = None    # Fault hook: between the edges that take Strobe and Data to 0
    early_rate_mbps: float | None = None  # Fault hook: switch TX rate in Connecting
    simult_ns: float = 0.2
    seed: int = 1


def now() -> float:
    """Current simulation time in nanoseconds (picosecond resolution)."""
    return get_sim_time("ps") / 1000.0


def _odd_parity(prev_parity: int, dc_flag: int, flip: bool = False) -> int:
    """Odd parity covering previous payload/control bits, current DC flag, and P (§7.4)."""
    p = (prev_parity ^ dc_flag ^ 1) & 1
    return p ^ 1 if flip else p


def encode_ctrl(code: tuple[int, int], prev_parity: int, bad_parity: bool = False) -> tuple[list[int], int]:
    """Encode 4-bit control character [P, 1, c0, c1] and return (bits, next_prev_parity)."""
    return [_odd_parity(prev_parity, 1, bad_parity), 1, code[0], code[1]], (code[0] ^ code[1])


def encode_data(byte: int, prev_parity: int, bad_parity: bool = False) -> tuple[list[int], int]:
    """Encode 10-bit data character [P, 0, D0..D7] (LSB first) and return (bits, next_prev_parity)."""
    payload = [(byte >> i) & 1 for i in range(8)]
    return [_odd_parity(prev_parity, 0, bad_parity), 0] + payload, (sum(payload) & 1)


async def _next_ds_edge(d_pin, s_pin, prev_d: int, prev_s: int,
                        timeout_ns: float | None = None, simult_ns: float = 0.2,
                        abort: Event | None = None):
    """Wait for the next Data-Strobe transition.

    Returns (kind, t_ns, cur_d, cur_s) where kind is "bit", "both", "timeout", or "abort".
    """
    if abort is not None and abort.is_set():
        return "abort", now(), prev_d, prev_s
    t_d, t_s = d_pin.change(), s_pin.change()
    triggers = [t_d, t_s]
    t_to = delay(max(timeout_ns, 0.001)) if timeout_ns is not None else None
    if t_to is not None:
        triggers.append(t_to)
    t_ab = abort.wait() if abort is not None else None
    if t_ab is not None:
        triggers.append(t_ab)
    fired = await First(*triggers)
    if fired is t_ab:
        return "abort", now(), d_pin.read(), s_pin.read()
    if fired is t_to:
        return "timeout", now(), d_pin.read(), s_pin.read()
    t_edge = now()
    if simult_ns > 0:
        await delay(simult_ns)
    cur_d, cur_s = d_pin.read(), s_pin.read()
    d_changed = cur_d != prev_d
    s_changed = cur_s != prev_s
    if d_changed and s_changed:
        return "both", t_edge, cur_d, cur_s
    if not d_changed and not s_changed:
        return "both", t_edge, cur_d, cur_s  # Glitch returned within simult_ns
    return "bit", t_edge, cur_d, cur_s


class _CharDecoder:
    """Bit-level SpaceWire character and control-code decoder (§7.2–§7.4, §8.5.3.2)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.got_null = False
        self.null_window: list[int] = []
        self.bit_count = 0
        self.char_bits: list[int] = []
        self.prev_parity = 0
        self.in_esc = False

    def feed(self, bit: int) -> list[tuple[str, int | str | None]]:
        """Feed one decoded bit; return list of events (NULL, FCT, DATA, EOP, EEP, TIME, PARITY_ERR, ESC_ERR)."""
        self.bit_count += 1
        if not self.got_null:
            self.null_window = self.null_window[-8:] + [bit]
            # The nine bits of §8.5.3.2e. The last one is already the parity bit of the next character.
            if self.null_window == [0, 1, 1, 1, 0, 1, 0, 0, 0]:
                self.got_null = True
                self.prev_parity = 0
                self.char_bits = [bit]
                self.in_esc = False
                return [("NULL", None)]
            return []

        self.char_bits.append(bit)
        if len(self.char_bits) < 2:
            return []
        dc = self.char_bits[1]
        needed = 4 if dc == 1 else 10
        if len(self.char_bits) < needed:
            return []

        bits = self.char_bits
        self.char_bits = []
        p = bits[0]
        events: list[tuple[str, int | str | None]] = []
        if (self.prev_parity ^ p ^ dc) != 1:
            events.append(("PARITY_ERR", None))
        self.prev_parity = sum(bits[2:]) & 1

        if dc == 1:
            kind = CTRL_NAMES[(bits[2], bits[3])]
            if self.in_esc:
                self.in_esc = False
                if kind == "FCT":
                    events.append(("NULL", None))
                else:
                    events.append(("ESC_ERR", kind))
            elif kind == "ESC":
                self.in_esc = True
            else:
                events.append((kind, None))
        else:
            value = sum(b << i for i, b in enumerate(bits[2:]))
            if self.in_esc:
                self.in_esc = False
                events.append(("TIME", value))
            else:
                events.append(("DATA", value))
        return events


class Node:
    """Full-duplex SpaceWire link node (ECSS-E-ST-50-12C).

    Wires are seen from the chip: Node drives d_in/s_in and reads d_out/s_out.
    """

    def __init__(self, d_in, s_in, d_out, s_out, config: NodeConfig | None = None, **kwargs):
        if config is None:
            self.cfg = NodeConfig(**kwargs)
        else:
            self.cfg = NodeConfig(**{**config.__dict__, **kwargs})
        self.d_in, self.s_in = d_in, s_in
        self.d_out, self.s_out = d_out, s_out
        self.time = Timebase(ppm=self.cfg.ppm, jitter_ns=self.cfg.jitter_ns, seed=self.cfg.seed)

        self.state = State.ERROR_RESET
        self.got_bit = False
        self.got_null = False
        self.tx_credit = 0
        self.rx_credit = 0
        self._rx_enabled = False
        self._tx_mode = "OFF"  # "OFF", "NULL", "FCT", "RUN"
        self._d_level = 0
        self._s_level = 0
        self._last_tx_edge_t = 0.0
        self.d_in.drive(0)
        self.s_in.drive(0)

        self._packets: list[Packet] = []
        self._rx_buf = bytearray()
        self._time_codes: list[TimeCode] = []

        self._tx_nchars: deque[tuple[str, int | None, Event | None]] = deque()
        self._tx_times: deque[tuple[int, Event | None]] = deque()
        self._faults: deque[tuple[str, object, Event | None]] = deque()
        self._early_hooks: deque[tuple[State, str, Event | None]] = deque()
        self._first_bit_fault: Event | None = None
        self._next_fct_time = 0.0

        self._fsm_wake = Event()
        self._rx_wake = Event()
        self._tx_wake = Event()
        self._tx_abort = Event()
        self._state_event = Event()
        self._pending_error = False
        self._pending_got_fct = False
        self._pending_got_nchar = False
        self._pending_got_time = False

    def _wake_fsm(self):
        self._fsm_wake.set()

    def _set_state(self, new_state: State):
        self.state = new_state
        self._state_event.set()
        self._state_event.clear()

    def set_control(self, *, link_start: bool | None = None, auto_start: bool | None = None,
                    link_disabled: bool | None = None):
        if link_start is not None:
            self.cfg.link_start = link_start
        if auto_start is not None:
            self.cfg.auto_start = auto_start
        if link_disabled is not None:
            self.cfg.link_disabled = link_disabled
        self._wake_fsm()

    def packets(self) -> list[Packet]:
        """Return all received packets as Packet(data, end)."""
        return list(self._packets)

    def time_codes(self) -> list[TimeCode]:
        """Return all received time-codes as TimeCode(value, flags)."""
        return list(self._time_codes)

    async def wait_state(self, target: State, timeout_ns: float = 200_000.0):
        """Wait until the link reaches target state."""
        deadline = now() + timeout_ns
        while self.state != target:
            left = deadline - now()
            if left <= 0:
                raise TimeoutError(f"timed out waiting for {target.value} (in {self.state.value})")
            await First(self._state_event.wait(), delay(left))

    async def wait_run(self, timeout_ns: float = 200_000.0):
        """Wait until the link enters the Run state."""
        await self.wait_state(State.RUN, timeout_ns=timeout_ns)

    async def send_packet(self, data: bytes | bytearray, end: str = "EOP",
                          timeout_ns: float | None = None) -> bool:
        """Queue and transmit a SpaceWire packet ending in EOP or EEP.

        Returns True once sent, or False if aborted by a link reset.
        """
        if end not in ("EOP", "EEP"):
            raise ValueError(f"end must be 'EOP' or 'EEP', got {end!r}")
        done = Event()
        self._tx_nchars.extend(("DATA", b, None) for b in data)
        self._tx_nchars.append((end, None, done))
        self._tx_wake.set()
        if timeout_ns is None:
            await done.wait()
        else:
            await First(done.wait(), delay(timeout_ns))
            if not done.is_set():
                raise TimeoutError(f"send_packet timed out after {timeout_ns} ns")
        return self.state == State.RUN

    async def send_time(self, n: int, flags: int = 0) -> bool:
        """Queue and transmit a Time-Code (highest TX priority, consumes no credit)."""
        value = ((flags & 0x3) << 6) | (n & 0x3F) if flags else (n & 0xFF)
        done = Event()
        self._tx_times.append((value, done))
        self._tx_wake.set()
        await done.wait()
        return self.state == State.RUN

    # ---- Deliberate fault injection helpers ----

    async def inject_parity_error(self):
        """Invert the parity bit of the next transmitted character."""
        done = Event()
        self._faults.append(("PARITY", None, done))
        self._tx_wake.set()
        await done.wait()

    async def inject_silence(self, duration_ns: float = 1500.0, hold_levels: bool = True):
        """Hold Data and Strobe still for duration_ns (triggers disconnect at peer)."""
        done = Event()
        self._faults.append(("SILENCE", (duration_ns, hold_levels), done))
        self._tx_wake.set()
        await done.wait()

    async def inject_credit_error(self, kind: str = "data", byte: int = 0x55):
        """Inject a credit violation: 'data' (exceed TX credit) or 'fct' (exceed 56 RX credit)."""
        if kind not in ("data", "fct"):
            raise ValueError(f"kind must be 'data' or 'fct', got {kind!r}")
        done = Event()
        self._faults.append(("CREDIT", (kind, byte), done))
        self._tx_wake.set()
        await done.wait()

    async def inject_escape_error(self, follow: str = "ESC"):
        """Send ESC followed by an illegal control character (ESC, EOP, or EEP)."""
        if follow not in ("ESC", "EOP", "EEP"):
            raise ValueError(f"follow must be 'ESC', 'EOP', or 'EEP', got {follow!r}")
        done = Event()
        self._faults.append(("ESC", follow, done))
        self._tx_wake.set()
        await done.wait()

    async def inject_early(self, char: str = "FCT", in_state: State = State.STARTED):
        """Send char ('FCT', 'DATA', 'EOP', 'EEP', 'TIME') while in in_state."""
        if char not in ("FCT", "DATA", "EOP", "EEP", "TIME"):
            raise ValueError(f"unsupported early char {char!r}")
        done = Event()
        self._early_hooks.append((in_state, char, done))
        self._tx_wake.set()
        await done.wait()

    async def inject_ds_error(self):
        """Toggle both Data and Strobe simultaneously on the next bit."""
        done = Event()
        self._faults.append(("DS", None, done))
        self._tx_wake.set()
        await done.wait()

    async def inject_first_bit_error(self):
        """Start the next TX burst with parity bit 1 (Data edge before Strobe)."""
        done = Event()
        self._first_bit_fault = done
        self._tx_wake.set()
        await done.wait()

    # ---- Internal state machine, TX, and RX tasks ----

    def _enter_error_reset(self):
        if self._rx_buf:
            # Spill partial packet with EEP on link failure (§8.9.2).
            self._packets.append(Packet(bytes(self._rx_buf), "EEP"))
            self._rx_buf.clear()
        self._rx_enabled = False
        self._tx_mode = "OFF"
        self._tx_abort.set()
        self._rx_wake.set()
        self.got_bit = False
        self.got_null = False
        self.tx_credit = 0
        self.rx_credit = 0
        self._pending_error = False
        self._pending_got_fct = False
        self._pending_got_nchar = False
        self._pending_got_time = False
        # Abort waiters for uncompleted packets/time-codes.
        while self._tx_nchars:
            _, _, ev = self._tx_nchars.popleft()
            if ev is not None:
                ev.set()
        while self._tx_times:
            _, ev = self._tx_times.popleft()
            if ev is not None:
                ev.set()
        self._set_state(State.ERROR_RESET)

    def _link_enabled(self) -> bool:
        return (not self.cfg.link_disabled) and (
            self.cfg.link_start or (self.cfg.auto_start and self.got_null)
        )

    def _signal_error(self):
        if not self.cfg.ignore_errors:
            self._pending_error = True
            self._wake_fsm()

    async def _wait_fsm(self, timeout_ns: float | None = None) -> bool:
        """Wait for an FSM wakeup or timeout (scaled by local oscillator). Returns True if timed out."""
        if self._fsm_wake.is_set():
            self._fsm_wake.clear()
            return False
        if timeout_ns is None:
            await self._fsm_wake.wait()
            self._fsm_wake.clear()
            return False
        deadline = now() + timeout_ns * self.time.scale
        while True:
            left = deadline - now()
            if left <= 0:
                return True
            await First(self._fsm_wake.wait(), delay(left))
            if self._fsm_wake.is_set():
                self._fsm_wake.clear()
                return False

    async def _fsm_loop(self):
        """ECSS-E-ST-50-12C §8.5.2 six-state Link State Machine."""
        while True:
            # 8.5.2.2 ErrorReset: both TX and RX reset for 6.4 us nominal.
            self._enter_error_reset()
            await delay(self.cfg.error_reset_ns * self.time.scale)

            # 8.5.2.3 ErrorWait: RX enabled, TX stays reset for 12.8 us nominal.
            self._set_state(State.ERROR_WAIT)
            self._rx_enabled = True
            self._rx_wake.set()
            wait_end = now() + self.cfg.error_wait_ns * self.time.scale
            errored = False
            while True:
                seen = self._pending_error or self._pending_got_fct or self._pending_got_nchar or self._pending_got_time
                if seen and not self.cfg.ignore_errors:
                    errored = True
                    break
                left = wait_end - now()
                if left <= 0:
                    break
                await First(self._fsm_wake.wait(), delay(left))
                self._fsm_wake.clear()
            if errored:
                continue

            # 8.5.2.4 Ready: wait for LinkEnabled; errors or unexpected chars return to ErrorReset.
            self._set_state(State.READY)
            while True:
                seen = self._pending_error or self._pending_got_fct or self._pending_got_nchar or self._pending_got_time
                if seen and not self.cfg.ignore_errors:
                    errored = True
                    break
                if self._link_enabled():
                    break
                await self._wait_fsm()
            if errored:
                continue

            # 8.5.2.5 Started: transmit NULLs only; 12.8 us timeout; gotNULL -> Connecting.
            if self.cfg.ignore_errors:
                self._pending_error = self._pending_got_fct = self._pending_got_nchar = self._pending_got_time = False
            self._set_state(State.STARTED)
            self._tx_abort.clear()
            self._tx_mode = "NULL"
            self._tx_wake.set()
            start_end = now() + self.cfg.timeout_ns * self.time.scale
            while True:
                if (self._pending_error or self._pending_got_fct
                        or self._pending_got_nchar or self._pending_got_time):
                    errored = True
                    break
                if self.got_null:
                    break
                left = start_end - now()
                if left <= 0:
                    errored = True
                    break
                await First(self._fsm_wake.wait(), delay(left))
                self._fsm_wake.clear()
            if errored:
                continue

            # 8.5.2.6 Connecting: transmit FCTs and NULLs; 12.8 us timeout; gotFCT -> Run.
            self._set_state(State.CONNECTING)
            self._next_fct_time = now()
            self._tx_mode = "FCT"
            self._tx_wake.set()
            conn_end = now() + self.cfg.timeout_ns * self.time.scale
            while True:
                if self._pending_error or self._pending_got_nchar or self._pending_got_time:
                    errored = True
                    break
                if self._pending_got_fct:
                    self._pending_got_fct = False
                    break
                left = conn_end - now()
                if left <= 0:
                    errored = True
                    break
                await First(self._fsm_wake.wait(), delay(left))
                self._fsm_wake.clear()
            if errored:
                continue

            # 8.5.2.7 Run: full duplex transfer of Time-Codes, FCTs, N-Chars, NULLs.
            self._set_state(State.RUN)
            self._tx_mode = "RUN"
            self._tx_wake.set()
            while True:
                if self._pending_error or self.cfg.link_disabled:
                    break
                await self._wait_fsm()

    async def _rx_loop(self):
        """DS receiver, disconnect timer (850 ns), character decoder, and credit checker."""
        decoder = _CharDecoder()
        while True:
            while not self._rx_enabled:
                self._rx_wake.clear()
                await self._rx_wake.wait()

            decoder.reset()
            prev_d, prev_s = self.d_out.read(), self.s_out.read()
            last_edge_t = None

            while self._rx_enabled:
                timeout = None
                if self.got_bit and last_edge_t is not None:
                    elapsed = now() - last_edge_t
                    timeout = max(0.001, self.cfg.disconnect_ns * self.time.scale - elapsed)
                self._rx_wake.clear()
                kind, t_edge, cur_d, cur_s = await _next_ds_edge(
                    self.d_out, self.s_out, prev_d, prev_s,
                    timeout_ns=timeout, simult_ns=self.cfg.simult_ns,
                    abort=self._rx_wake,
                )
                if not self._rx_enabled:
                    break
                if kind == "abort":
                    continue
                if kind == "timeout":
                    self._signal_error()
                    break
                prev_d, prev_s = cur_d, cur_s
                last_edge_t = t_edge
                if not self.got_bit:
                    self.got_bit = True
                if kind == "both":
                    # Simultaneous D+S transition: do not hang up (§5.4.3), treat as corrupted bit.
                    continue

                for ev_kind, ev_val in decoder.feed(cur_d):
                    self._handle_rx_event(ev_kind, ev_val)
                    if self._pending_error:
                        break

    def _handle_rx_event(self, kind: str, val):
        if kind in ("PARITY_ERR", "ESC_ERR"):
            self._signal_error()
            return
        if kind == "NULL":
            if not self.got_null:
                self.got_null = True
                self._wake_fsm()
            return
        if kind == "FCT":
            if self.state in (State.CONNECTING, State.RUN):
                if self.tx_credit + CREDIT_PER_FCT > MAX_CREDIT:
                    self._signal_error()
                    return
                self.tx_credit += CREDIT_PER_FCT
                self._tx_wake.set()
            self._pending_got_fct = True
            self._wake_fsm()
            return
        if kind == "TIME":
            if self.state == State.RUN:
                self._time_codes.append(TimeCode(val & 0x3F, (val >> 6) & 0x3))
            else:
                self._pending_got_time = True
                self._wake_fsm()
            return
        # N-Char: DATA, EOP, EEP
        if self.state != State.RUN:
            self._pending_got_nchar = True
            self._wake_fsm()
            return
        if self.rx_credit <= 0:
            self._signal_error()
            return
        self.rx_credit -= 1
        if kind == "DATA":
            self._rx_buf.append(val)
        else:
            self._packets.append(Packet(bytes(self._rx_buf), kind))
            self._rx_buf.clear()
        self._tx_wake.set()

    def _current_tx_mbps(self) -> float:
        if self._tx_mode == "RUN":
            return self.cfg.run_mbps
        if self._tx_mode == "FCT" and self.cfg.early_rate_mbps is not None:
            return self.cfg.early_rate_mbps
        return self.cfg.init_mbps

    async def _controlled_reset_tx(self):
        """Return Data and Strobe to (0, 0) without simultaneous transitions (§5.4.3)."""
        if self._d_level == 0 and self._s_level == 0:
            return
        step_ns = self.cfg.line_reset_ns or min(100.0, 1000.0 / max(self._current_tx_mbps(), INIT_MBPS)) * self.time.scale
        if self._s_level == 1:
            wait = max(10.0, self._last_tx_edge_t + step_ns - now())
            await delay(wait)
            self._s_level = 0
            self._last_tx_edge_t = now()
            self.s_in.drive(0)
        if self._d_level == 1:
            wait = max(10.0, self._last_tx_edge_t + step_ns - now())
            await delay(wait)
            self._d_level = 0
            self._last_tx_edge_t = now()
            self.d_in.drive(0)

    def _can_send_fct(self) -> bool:
        limit = min(self.cfg.rx_credit_max, MAX_CREDIT)
        return (self.rx_credit + CREDIT_PER_FCT <= limit) and (now() >= self._next_fct_time - 1e-6)

    async def _tx_loop(self):
        """DS transmitter with oscillator ppm, non-accumulating jitter, and D/S skew."""
        while True:
            if self._tx_mode == "OFF":
                await self._controlled_reset_tx()
                self._tx_wake.clear()
                if self._tx_mode == "OFF":
                    await self._tx_wake.wait()
                continue

            # Start of a new active burst: reset parity and send initial NULL first (§8.5.2.5).
            prev_parity = 0
            first_char = True
            grid_t: float | None = None

            async def send_bits(bits: list[int], ds_both_first: bool = False) -> bool:
                nonlocal grid_t
                for idx, bit in enumerate(bits):
                    if self._tx_abort.is_set() or self._tx_mode == "OFF":
                        return False
                    period = (1000.0 / self._current_tx_mbps()) * self.time.scale
                    if ds_both_first and idx == 0:
                        next_d, next_s = self._d_level ^ 1, self._s_level ^ 1
                        wire = "BOTH"
                    elif bit == self._d_level:
                        next_d, next_s = self._d_level, self._s_level ^ 1
                        wire = "S"
                    else:
                        next_d, next_s = bit, self._s_level
                        wire = "D"

                    sk = 0.0
                    if self.cfg.skew_ns > 0 and wire == "S":
                        sk = self.cfg.skew_ns
                    elif self.cfg.skew_ns < 0 and wire == "D":
                        sk = -self.cfg.skew_ns

                    if grid_t is None:
                        t_nom = now()
                        t_edge = t_nom + sk
                        grid_t = t_nom + period
                    else:
                        jit = self.time.random.uniform(-self.cfg.jitter_ns, self.cfg.jitter_ns)
                        t_edge = grid_t + jit + sk
                        grid_t += period

                    wait_ns = t_edge - now()
                    if wait_ns > 0:
                        await First(delay(wait_ns), self._tx_abort.wait())
                        if self._tx_abort.is_set() or self._tx_mode == "OFF":
                            return False

                    self._d_level, self._s_level = next_d, next_s
                    self._last_tx_edge_t = now()
                    if wire == "BOTH":
                        self.d_in.drive(next_d)
                        self.s_in.drive(next_s)
                    elif wire == "D":
                        self.d_in.drive(next_d)
                    else:
                        self.s_in.drive(next_s)
                return True

            while self._tx_mode != "OFF" and not self._tx_abort.is_set():
                # Very first character after TX enable is always NULL with P=0 (§8.5.2.5).
                if first_char:
                    first_char = False
                    bad_first = self._first_bit_fault is not None
                    ev = self._first_bit_fault
                    self._first_bit_fault = None
                    b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity, bad_parity=bad_first)
                    b2, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                    ok = await send_bits(b1 + b2)
                    if ev is not None:
                        ev.set()
                    if not ok:
                        break
                    continue

                # Check early-character hooks matching the current state.
                if self._early_hooks and self._early_hooks[0][0] == self.state:
                    _, char_kind, ev = self._early_hooks.popleft()
                    if char_kind == "FCT":
                        bits, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                    elif char_kind == "DATA":
                        bits, prev_parity = encode_data(0xA5, prev_parity)
                    elif char_kind == "EOP":
                        bits, prev_parity = encode_ctrl(CTRL_EOP, prev_parity)
                    elif char_kind == "EEP":
                        bits, prev_parity = encode_ctrl(CTRL_EEP, prev_parity)
                    else:  # TIME
                        b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                        b2, prev_parity = encode_data(0x01, prev_parity)
                        bits = b1 + b2
                    ok = await send_bits(bits)
                    if ev is not None:
                        ev.set()
                    if not ok:
                        break
                    continue

                # Check queued fault injections (active once in Run, or immediately for SILENCE/DS/PARITY/ESC).
                if self._faults:
                    f_kind, f_arg, f_ev = self._faults.popleft()
                    if f_kind == "PARITY":
                        b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity, bad_parity=True)
                        b2, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                        ok = await send_bits(b1 + b2)
                        if f_ev is not None:
                            f_ev.set()
                        if not ok:
                            break
                        continue
                    if f_kind == "DS":
                        b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                        b2, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                        ok = await send_bits(b1 + b2, ds_both_first=True)
                        if f_ev is not None:
                            f_ev.set()
                        if not ok:
                            break
                        continue
                    if f_kind == "SILENCE":
                        dur_ns, hold_levels = f_arg
                        if hold_levels and self._d_level == 0 and self._s_level == 0:
                            # Ensure at least one wire is high when testing non-zero idle levels.
                            b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                            await send_bits(b1[:2])
                        await First(delay(dur_ns), self._tx_abort.wait())
                        grid_t = None
                        if f_ev is not None:
                            f_ev.set()
                        continue
                    if f_kind == "ESC":
                        code = {"ESC": CTRL_ESC, "EOP": CTRL_EOP, "EEP": CTRL_EEP}[f_arg]
                        b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                        b2, prev_parity = encode_ctrl(code, prev_parity)
                        ok = await send_bits(b1 + b2)
                        if f_ev is not None:
                            f_ev.set()
                        if not ok:
                            break
                        continue
                    if f_kind == "CREDIT":
                        c_kind, byte_val = f_arg
                        if c_kind == "data":
                            # Drain remaining credit plus one extra uncredited byte.
                            count = self.tx_credit + 1
                            ok = True
                            for _ in range(count):
                                bits, prev_parity = encode_data(byte_val, prev_parity)
                                ok = await send_bits(bits)
                                if not ok:
                                    break
                                if self.tx_credit > 0:
                                    self.tx_credit -= 1
                            if f_ev is not None:
                                f_ev.set()
                            if not ok:
                                break
                            continue
                        # c_kind == "fct": send enough FCTs to exceed 56 outstanding credits.
                        extra = max(1, (MAX_CREDIT - self.rx_credit) // CREDIT_PER_FCT + 1)
                        ok = True
                        for _ in range(extra):
                            bits, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                            ok = await send_bits(bits)
                            if not ok:
                                break
                            self.rx_credit += CREDIT_PER_FCT
                        if f_ev is not None:
                            f_ev.set()
                        if not ok:
                            break
                        continue

                # Standard priority order (§8.4): Time-Code > FCT > N-Char > NULL.
                if self._tx_mode == "RUN" and self._tx_times:
                    tc_val, ev = self._tx_times.popleft()
                    b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                    b2, prev_parity = encode_data(tc_val, prev_parity)
                    ok = await send_bits(b1 + b2)
                    if ev is not None:
                        ev.set()
                    if not ok:
                        break
                    continue

                if self._tx_mode in ("FCT", "RUN") and self._can_send_fct():
                    bits, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                    ok = await send_bits(bits)
                    if not ok:
                        break
                    self.rx_credit += CREDIT_PER_FCT
                    if self.cfg.fct_delay_ns > 0:
                        self._next_fct_time = now() + self.cfg.fct_delay_ns * self.time.scale
                    continue

                if self._tx_mode == "RUN" and self._tx_nchars and self.tx_credit > 0:
                    n_kind, n_val, ev = self._tx_nchars.popleft()
                    self.tx_credit -= 1
                    if n_kind == "DATA":
                        bits, prev_parity = encode_data(n_val, prev_parity)
                    elif n_kind == "EOP":
                        bits, prev_parity = encode_ctrl(CTRL_EOP, prev_parity)
                    else:
                        bits, prev_parity = encode_ctrl(CTRL_EEP, prev_parity)
                    ok = await send_bits(bits)
                    if ev is not None:
                        ev.set()
                    if not ok:
                        break
                    continue

                # Default filler: NULL (ESC + FCT).
                b1, prev_parity = encode_ctrl(CTRL_ESC, prev_parity)
                b2, prev_parity = encode_ctrl(CTRL_FCT, prev_parity)
                if not await send_bits(b1 + b2):
                    break

    async def run(self):
        """Run RX, FSM, and TX tasks until cancelled."""
        tasks = [
            cocotb.start_soon(self._rx_loop()),
            cocotb.start_soon(self._fsm_loop()),
            cocotb.start_soon(self._tx_loop()),
        ]
        try:
            await First(*(t.complete for t in tasks))
            for task in tasks:
                if task.done():
                    task.result()
        finally:
            for task in tasks:
                task.cancel()


class Checker:
    """Passive SpaceWire protocol checker for what the chip drives on (d_out, s_out).

    Optionally observes driverless (d_in, s_in) to track peer FCT credits, peer errors,
    and external state-machine expectations without reading any Node internals.
    """

    def __init__(
        self,
        d_in,
        s_in,
        d_out,
        s_out,
        report,
        *,
        rate_margin_ns: float = 0.2,
        simult_ns: float = 0.2,
        reaction_ns: float = 2000.0,
        character_ns: float | None = None,
        check_initial_wait: bool = False,
    ):
        self.d_in, self.s_in = d_in, s_in
        self.d_out, self.s_out = d_out, s_out
        self.report = report
        self.rate_margin_ns = rate_margin_ns
        self.simult_ns = simult_ns
        self.reaction_ns = reaction_ns                      # to a parity error or a disconnect
        self.character_ns = character_ns or reaction_ns     # to an escape or credit error, or an early character
        self.check_initial_wait = check_initial_wait

        self._peer_observed = d_in is not None and s_in is not None
        self.packets: list[Packet] = []
        self.time_codes: list[TimeCode] = []

        # Shared link context updated from wires alone.
        self._chip_active = False
        self._chip_tx_start: float | None = None
        self._chip_silent_since: float | None = None
        self._silent_fault: float | None = None     # last peer error while the chip was silent
        self._peer_got_bit = False
        self._peer_got_null = False
        self._peer_null_time: float | None = None
        self._peer_got_fct = False
        self._chip_tx_credit = 0
        self._chip_rx_credit = 0
        self._must_silence_by: float | None = None
        self._must_silence_reason = ""
        self._chip_wake = Event()

    def _peer_fault(self, seen_ns: float, reason: str, last_ns: float | None = None):
        """The chip sees an error of the peer at seen_ns, at the latest at last_ns."""
        if self._chip_active:
            on_line = reason in ("peer disconnect", "peer PARITY_ERR")
            deadline_ns = (last_ns or seen_ns) + (self.reaction_ns if on_line else self.character_ns)
            if self._must_silence_by is None or deadline_ns < self._must_silence_by:
                self._must_silence_by = deadline_ns
                self._must_silence_reason = reason
                self._chip_wake.set()
        elif self._chip_silent_since is not None:
            # In ErrorWait or Ready it goes back to ErrorReset, and both delays start again.
            self._silent_fault = seen_ns
            self._peer_got_null = False

    def _reset_link_context(self, silent_at: float):
        self._chip_active = False
        self._chip_tx_start = None
        self._chip_silent_since = silent_at
        self._silent_fault = None
        self._peer_got_null = False
        self._peer_null_time = None
        self._peer_got_fct = False
        self._chip_tx_credit = 0
        self._chip_rx_credit = 0
        self._must_silence_by = None
        self._must_silence_reason = ""

    def _chip_in_error_reset(self, t: float, length_ns: float) -> bool:
        """Only the peer errors that come while the chip is silent count from the last one of them."""
        since = self._chip_silent_since if self._silent_fault is None else self._silent_fault
        return not self._chip_active and since is not None and t - since < length_ns

    async def _watch_peer(self):
        """Passively decode peer traffic on (d_in, s_in) to track credits and peer faults."""
        decoder = _CharDecoder()
        prev_d, prev_s = self.d_in.read(), self.s_in.read()
        last_edge_t: float | None = None

        while True:
            timeout = None
            if self._peer_got_bit and last_edge_t is not None:
                elapsed = now() - last_edge_t
                timeout = max(0.001, MAX_DISCONNECT_NS - elapsed)
            kind, t_edge, cur_d, cur_s = await _next_ds_edge(
                self.d_in, self.s_in, prev_d, prev_s,
                timeout_ns=timeout, simult_ns=self.simult_ns,
            )
            if kind == "timeout":
                if self._peer_got_bit:
                    self._peer_got_bit = False
                    decoder.reset()
                    if self._chip_active or not self._chip_in_error_reset(last_edge_t, MAX_ERROR_RESET_NS):
                        self._peer_fault(last_edge_t + MIN_DISCONNECT_NS, "peer disconnect", last_edge_t + MAX_DISCONNECT_NS)
                continue

            prev_d, prev_s = cur_d, cur_s
            last_edge_t = t_edge
            if not self._peer_got_bit:
                self._peer_got_bit = True
            if kind == "both":
                continue

            # Ignore peer bits received while the chip is still in ErrorReset (< 5.82 us).
            if self._chip_in_error_reset(t_edge, MIN_ERROR_RESET_NS):
                decoder.reset()
                continue

            for ev_kind, _ in decoder.feed(cur_d):
                if ev_kind in ("PARITY_ERR", "ESC_ERR"):
                    self._peer_fault(t_edge, f"peer {ev_kind}")
                    continue
                if ev_kind == "NULL":
                    if not self._peer_got_null:
                        self._peer_got_null = True
                        self._peer_null_time = t_edge
                        self._chip_wake.set()
                    continue
                if ev_kind == "FCT":
                    if not self._chip_active or not self._peer_got_null:
                        self._peer_fault(t_edge, "peer early FCT")
                        continue
                    if self._chip_tx_credit + CREDIT_PER_FCT > MAX_CREDIT:
                        self._peer_fault(t_edge, "peer FCT overflow")
                        continue
                    self._chip_tx_credit += CREDIT_PER_FCT
                    if not self._peer_got_fct:
                        self._peer_got_fct = True
                        self._chip_wake.set()
                    continue
                if ev_kind == "TIME":
                    if not self._chip_active or not self._peer_got_fct:
                        self._peer_fault(t_edge, "peer early Time-Code")
                    continue
                # N-Char from peer (DATA, EOP, EEP)
                if not self._chip_active or not self._peer_got_fct:
                    self._peer_fault(t_edge, f"peer early {ev_kind}")
                elif self._chip_rx_credit <= 0:
                    self._peer_fault(t_edge, "peer N-Char with 0 credit")
                else:
                    self._chip_rx_credit -= 1

    async def _watch_chip(self):
        """Observe and check every rule on what the chip drives on (d_out, s_out)."""
        prev_d, prev_s = self.d_out.read(), self.s_out.read()
        if self.check_initial_wait:
            self._chip_silent_since = now()

        while True:
            # ---- SILENT state: wait for chip to begin transmitting ----
            self._chip_wake.clear()
            kind, t_start, cur_d, cur_s = await _next_ds_edge(
                self.d_out, self.s_out, prev_d, prev_s,
                simult_ns=self.simult_ns,
            )
            prev_d, prev_s = cur_d, cur_s

            if self._chip_silent_since is not None:
                # An error that comes when the chip is about to start may be too late to stop it.
                late = self._silent_fault is None or t_start - self._silent_fault < self.reaction_ns
                since = self._chip_silent_since if late else self._silent_fault
                # A chip that still has characters to read enters ErrorReset after them, and does not see errors before its end.
                behind = self._chip_silent_since + self.character_ns - self.reaction_ns
                unseen = not late and since < behind + MAX_ERROR_RESET_NS and behind > self._chip_silent_since
                self.report.at_least("WAIT", t_start - since, MIN_SILENCE_NS - unseen * MAX_ERROR_RESET_NS)

            self._chip_active = True
            self._chip_tx_start = t_start
            self._must_silence_by = None
            self._must_silence_reason = ""
            if kind == "both":
                self.report.add("DS", "both Data and Strobe changed on startup edge")

            # ---- ACTIVE state: check every bit, character, credit, and timeout ----
            last_edge_t = t_start
            char_bits = [cur_d] if kind == "bit" else []
            prev_parity = 0
            first_char = True
            first_symbol = True
            in_esc = False
            in_run_local = False
            pkt_buf = bytearray()
            timeout_reported = False
            ds_corrupted = False
            # Defer startup rate and final-character checks so a 1-2 edge controlled reset
            # to (0, 0) immediately before silence is not mistaken for a real character or bit.
            pending_rates: deque[tuple[float, bool]] = deque()
            shortest = MAX_RUN_BIT_NS
            pending_char: tuple[list[int], int, bool] | None = None

            def flush_rate(item: tuple[float, bool]):
                nonlocal shortest
                r_dt, r_in_run = item
                shortest = min(shortest, r_dt)
                if not r_in_run:
                    if r_dt < MIN_INIT_BIT_NS - self.rate_margin_ns:
                        self.report.add("RATE", f"startup bit {r_dt:.2f} ns faster than 11 Mb/s")
                    elif r_dt > MAX_INIT_BIT_NS + self.rate_margin_ns:
                        self.report.add("RATE", f"startup bit {r_dt:.2f} ns slower than 9 Mb/s")
                elif r_dt > MAX_RUN_BIT_NS + self.rate_margin_ns:
                    self.report.add("RATE", f"Run bit {r_dt:.2f} ns slower than 2 Mb/s")

            def check_char(bits: list[int], expected_prev_parity: int, is_first_char: bool):
                nonlocal first_symbol, in_esc
                p, dc = bits[0], bits[1]
                if is_first_char:
                    if p != 0:
                        self.report.add("PARITY", "first bit after reset is 1 (expected 0)")
                elif (expected_prev_parity ^ p ^ dc) != 1:
                    self.report.add("PARITY", f"odd parity mismatch (prev={expected_prev_parity}, P={p}, DC={dc})")

                # Decode symbol and validate ESC sequences (§7.3, §8.5.3.7.4).
                if dc == 1:
                    c_name = CTRL_NAMES[(bits[2], bits[3])]
                    if in_esc:
                        in_esc = False
                        if c_name == "FCT":
                            sym, val = "NULL", None
                        else:
                            self.report.add("ESC", f"ESC followed by {c_name}")
                            return
                    elif c_name == "ESC":
                        in_esc = True
                        return
                    else:
                        sym, val = c_name, None
                else:
                    byte_val = sum(b << i for i, b in enumerate(bits[2:]))
                    if in_esc:
                        in_esc = False
                        sym, val = "TIME", byte_val
                    else:
                        sym, val = "DATA", byte_val

                # Check character order per state (§8.5.2.5–§8.5.2.7) and credits (§8.3).
                if first_symbol:
                    first_symbol = False
                    if sym != "NULL":
                        self.report.add("ORDER", f"first symbol after reset was {sym}, expected NULL")
                        return

                if sym == "NULL":
                    return

                if sym == "FCT":
                    if self._peer_observed and not self._peer_got_null:
                        self.report.add("ORDER", "FCT transmitted before peer sent NULL")
                        return
                    self._chip_rx_credit += CREDIT_PER_FCT
                    if self._chip_rx_credit > MAX_CREDIT:
                        self.report.add("CREDIT_MAX", f"outstanding credit {self._chip_rx_credit} exceeds 56")
                    return

                if sym == "TIME":
                    if self._peer_observed and not self._peer_got_fct:
                        self.report.add("ORDER", "Time-Code transmitted before Run state")
                        return
                    self.time_codes.append(TimeCode(val & 0x3F, (val >> 6) & 0x3))
                    return

                # N-Char: DATA, EOP, EEP
                if self._peer_observed and not self._peer_got_fct:
                    self.report.add("ORDER", f"{sym} transmitted before Run state")
                    return
                if self._peer_observed:
                    self._chip_tx_credit -= 1
                    if self._chip_tx_credit < 0:
                        self.report.add("CREDIT_TX", f"{sym} transmitted with no available credit")
                if sym == "DATA":
                    pkt_buf.append(val)
                else:
                    self.packets.append(Packet(bytes(pkt_buf), sym))
                    pkt_buf.clear()

            while True:
                now_t = now()
                silence_left = max(0.001, MAX_DISCONNECT_NS - (now_t - last_edge_t))
                kind, t_edge, cur_d, cur_s = await _next_ds_edge(
                    self.d_out, self.s_out, prev_d, prev_s,
                    timeout_ns=silence_left, simult_ns=self.simult_ns,
                )
                if kind == "timeout":
                    # Chip went silent (> 1000 ns with no transition).
                    if (prev_d, prev_s) != (0, 0):
                        self.report.add("SILENCE", f"silent with (D, S) = ({prev_d}, {prev_s}), expected (0, 0)")
                    for dt, _ in pending_rates:
                        if not shortest - self.rate_margin_ns <= dt <= MAX_LINE_RESET_NS + self.rate_margin_ns:
                            self.report.add("RESET", f"{dt:.2f} ns between the last edges, the shortest bit was {shortest:.2f} ns")
                    if pkt_buf:
                        self.packets.append(Packet(bytes(pkt_buf), "EEP"))
                        pkt_buf.clear()
                    self._reset_link_context(last_edge_t)
                    break

                prev_d, prev_s = cur_d, cur_s
                dt = t_edge - last_edge_t
                last_edge_t = t_edge

                # Flush any completed character now that we know transmission did not end in controlled reset.
                if pending_char is not None:
                    check_char(*pending_char)
                    pending_char = None

                # Check whether chip kept transmitting past a required silence deadline.
                if self._must_silence_by is not None and t_edge > self._must_silence_by:
                    self.report.add("SILENCE", f"chip did not fall silent on {self._must_silence_reason}")
                    self._must_silence_by = None
                if self._peer_observed and not timeout_reported:
                    if not self._peer_got_null:
                        if t_edge > self._chip_tx_start + MAX_START_TIMEOUT_NS + self.reaction_ns:
                            self.report.add("SILENCE", "chip did not time out of Started (12.8 us)")
                            timeout_reported = True
                    elif not self._peer_got_fct:
                        conn_start = max(self._chip_tx_start, self._peer_null_time or self._chip_tx_start)
                        if t_edge > conn_start + MAX_START_TIMEOUT_NS + self.reaction_ns:
                            self.report.add("SILENCE", "chip did not time out of Connecting (12.8 us)")
                            timeout_reported = True

                if kind == "both":
                    self.report.add("DS", "both Data and Strobe changed simultaneously")
                    char_bits.clear()
                    ds_corrupted = True
                    continue

                # Bit timing check (§6.6.1, §6.6.5, §6.6.6).
                if self._peer_observed:
                    if self._peer_got_fct:
                        in_run_local = True
                elif not first_symbol:      # without the wires of the peer, only the first NULL is surely before Run
                    in_run_local = True

                pending_rates.append((dt, in_run_local))
                if len(pending_rates) > 2:
                    flush_rate(pending_rates.popleft())

                if ds_corrupted:
                    continue

                # Assemble character; defer check by 1 edge to ignore controlled reset to (0, 0).
                char_bits.append(cur_d)
                if len(char_bits) < 2:
                    continue
                dc = char_bits[1]
                needed = 4 if dc == 1 else 10
                if len(char_bits) < needed:
                    continue

                bits = char_bits
                char_bits = []
                # Defer only 4-bit control chars ending at (0,0) when pre-Run or after ESC,
                # so a controlled reset (S->0, D->0) right before silence is not misread as EEP/ESC_ERR.
                if dc == 1 and (cur_d, cur_s) == (0, 0) and (not in_run_local or in_esc):
                    pending_char = (bits, prev_parity, first_char)
                else:
                    check_char(bits, prev_parity, first_char)
                first_char = False
                prev_parity = sum(bits[2:]) & 1

    async def run(self):
        """Run checker tasks until cancelled."""
        tasks = [cocotb.start_soon(self._watch_chip())]
        if self._peer_observed:
            tasks.append(cocotb.start_soon(self._watch_peer()))
        try:
            await First(*(t.complete for t in tasks))
            for task in tasks:
                if task.done():
                    task.result()
        finally:
            for task in tasks:
                task.cancel()
