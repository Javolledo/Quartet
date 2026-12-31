"""PS/2 keyboard/mouse protocol device models (Host, Device) and passive checker.

Standard: IBM Personal System/2 Hardware Interface Technical Reference (Keyboard & Auxiliary
Device Interface), open-collector CLK and DATA lines, 10 to 16.7 kHz clock (30..50 us low/high),
11-bit Device-to-Host frames, Host-to-Device Request-to-Send (>=100 us inhibit) with ACK bit,
and odd parity.
"""
from dataclasses import dataclass, field

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer

from common import Timebase


def _timer_ns(ns: float) -> Timer:
    return Timer(max(round(ns * 1000.0), 1), "ps")


# IBM PS/2 Technical Reference timing limits (ns)
CLK_LOW_MIN_NS = 30_000.0    # 30 us -> max 16.67 kHz
CLK_LOW_MAX_NS = 50_000.0    # 50 us -> min 10.0 kHz
CLK_HIGH_MIN_NS = 30_000.0   # 30 us
CLK_HIGH_MAX_NS = 50_000.0   # 50 us
DATA_SETUP_MIN_NS = 5_000.0  # 5 us (T1)
DATA_HOLD_MIN_NS = 5_000.0   # 5 us (T2)
INHIBIT_MIN_NS = 100_000.0   # 100 us minimum CLK low for Host inhibit / RTS
IDLE_MIN_NS = 50_000.0       # 50 us minimum bus idle before device transmits


def odd_parity(byte: int) -> int:
    """Return odd parity bit for an 8-bit byte (total 1s in byte + parity is odd)."""
    return (bin(byte & 0xFF).count("1") & 1) ^ 1


@dataclass
class Ps2Frame:
    direction: str  # "d2h" or "h2d"
    data: int
    parity_ok: bool = True
    stop_ok: bool = True
    ack_ok: bool = True
    start_ns: float = 0.0
    end_ns: float = 0.0


@dataclass
class Ps2ErrorInjection:
    clk_low_ns: float | None = None
    clk_high_ns: float | None = None
    data_setup_ns: float | None = None
    data_hold_ns: float | None = None
    bad_start: bool = False
    bad_parity: bool = False
    bad_stop: bool = False
    no_ack: bool = False
    inhibit_ns: float | None = None


class Ps2Device:
    """PS/2 device (keyboard/mouse) generating the 10-16.7 kHz clock for both directions."""

    def __init__(
        self,
        data_pin,
        clk_pin,
        clk_freq_hz: float = 12_500.0,
        timebase: Timebase | None = None,
        auto_reply: dict[int, list[int]] | None = None,
        rx_inject: Ps2ErrorInjection | None = None,
    ):
        self.data = data_pin
        self.clk = clk_pin
        half_ns = 0.5e9 / float(clk_freq_hz)
        self.clk_low_ns = half_ns
        self.clk_high_ns = half_ns
        self.time = timebase or Timebase()
        self.auto_reply = dict(auto_reply or {})
        self.rx_inject = rx_inject
        self.received_from_host: list[Ps2Frame] = []

    def idle(self):
        self.data.release()
        self.clk.release()

    async def _wait_bus_idle(self):
        """Wait until CLK and DATA are continuously high for at least IDLE_MIN_NS."""
        while True:
            if self.clk.read() == 0:
                await self.clk.wait_level(1)
            if self.data.read() == 0:
                await self.data.wait_level(1)
            t0 = get_sim_time("ns")
            await First(self.clk.falling(), self.data.falling(), self.time.wait(IDLE_MIN_NS))
            if self.clk.read() == 1 and self.data.read() == 1 and (get_sim_time("ns") - t0) >= IDLE_MIN_NS * self.time.scale - 50.0:
                return

    async def send_byte(self, value: int, inject: Ps2ErrorInjection | None = None, retry_on_inhibit: bool = True) -> bool:
        """Send one byte Device-to-Host (11 bits). Aborts & retries if Host inhibits CLK."""
        inj = inject or Ps2ErrorInjection()
        t_low = self.clk_low_ns if inj.clk_low_ns is None else inj.clk_low_ns
        t_high = self.clk_high_ns if inj.clk_high_ns is None else inj.clk_high_ns
        p_bit = odd_parity(value) ^ (1 if inj.bad_parity else 0)
        start_bit = 1 if inj.bad_start else 0
        stop_bit = 0 if inj.bad_stop else 1

        bits = [start_bit] + [((value >> i) & 1) for i in range(8)] + [p_bit, stop_bit]

        while True:
            await self._wait_bus_idle()
            aborted = False

            for idx, bit in enumerate(bits):
                # Check if host inhibited CLK while high
                if self.clk.read() == 0:
                    aborted = True
                    break

                # Drive DATA while CLK is high, then wait setup before pulling CLK low
                if idx == 0:
                    self.data.open_drain(bit)
                    setup = (0.5 * t_high) if inj.data_setup_ns is None else inj.data_setup_ns
                    await First(self.clk.falling(), self.time.wait(setup))
                    if self.clk.read() == 0:
                        aborted = True
                        break
                else:
                    if inj.data_hold_ns is not None and idx == 1:
                        # Inject short hold right after previous falling edge? Note we are at CLK rising here.
                        # Actually hold is measured from CLK falling to DATA change; handled below!
                        pass
                    if inj.data_setup_ns is not None and idx == 1:
                        pre = max(t_high - inj.data_setup_ns, 1_000.0)
                        await First(self.clk.falling(), self.time.wait(pre))
                        if self.clk.read() == 0:
                            aborted = True
                            break
                        self.data.open_drain(bit)
                        await First(self.clk.falling(), self.time.wait(inj.data_setup_ns))
                        if self.clk.read() == 0:
                            aborted = True
                            break
                    else:
                        half_hi = 0.5 * t_high
                        await First(self.clk.falling(), self.time.wait(half_hi))
                        if self.clk.read() == 0:
                            aborted = True
                            break
                        self.data.open_drain(bit)
                        await First(self.clk.falling(), self.time.wait(t_high - half_hi))
                        if self.clk.read() == 0:
                            aborted = True
                            break

                # Pull CLK low for t_low (Host samples DATA on falling edge)
                self.clk.open_drain(0)
                if inj.data_hold_ns is not None and idx == 0:
                    # Violate hold time: change DATA right after CLK falls while CLK is still low
                    await self.time.wait(inj.data_hold_ns)
                    self.data.open_drain(bit ^ 1)
                    await self.time.wait(max(t_low - inj.data_hold_ns, 1_000.0))
                else:
                    await self.time.wait(t_low)
                self.clk.open_drain(1)

                # Wait for CLK to rise (absorbing slow pull-up rise); if still low -> host inhibited!
                if not await self.clk.wait_level(1, timeout_ns=5_000.0):
                    aborted = True
                    break

            self.data.release()
            self.clk.release()

            if aborted:
                if not retry_on_inhibit:
                    return False
                # Wait for host inhibit (and possible H2D transfer) to finish, then retransmit
                await self.clk.wait_level(1)
                continue

            await self.time.wait(t_high)
            return True

    async def receive_from_host(self, inject: Ps2ErrorInjection | None = None) -> Ps2Frame:
        """Wait for Host Request-to-Send (CLK=1, DATA=0), clock in 10 bits, and send ACK on clock 11."""
        inj = inject or self.rx_inject or Ps2ErrorInjection()
        t_low = self.clk_low_ns if inj.clk_low_ns is None else inj.clk_low_ns
        t_high = self.clk_high_ns if inj.clk_high_ns is None else inj.clk_high_ns

        # Wait for RTS condition: CLK == 1 and DATA == 0
        while not (self.clk.read() == 1 and self.data.read() == 0):
            await First(self.clk.change(), self.data.change())

        start_ns = get_sim_time("ns")
        # Brief wait before generating 1st falling edge
        await self.time.wait(0.5 * t_high)

        bits: list[int] = []
        # 10 clocks: 8 data bits + parity + stop (Host drives DATA after CLK falls, Device samples on CLK rise)
        for i in range(10):
            self.clk.open_drain(0)
            await self.time.wait(t_low)
            self.clk.open_drain(1)
            await self.clk.wait_level(1)
            bits.append(self.data.read())
            if i < 9:
                await self.time.wait(t_high)
            else:
                await self.time.wait(0.5 * t_high)

        data = sum((bits[i] << i) for i in range(8))
        parity_bit = bits[8]
        stop_bit = bits[9]
        parity_ok = (parity_bit == odd_parity(data))
        stop_ok = (stop_bit == 1)

        # Clock 11: Device pulls DATA low (ACK = 0) mid-high, completes remaining 0.5 * t_high, then pulls CLK low
        ack_val = 1 if inj.no_ack else 0
        self.data.open_drain(ack_val)
        await self.time.wait(0.5 * t_high)
        self.clk.open_drain(0)
        await self.time.wait(t_low)
        self.clk.open_drain(1)
        await self.clk.wait_level(1)
        await self.time.wait(0.4 * t_high)
        self.data.release()
        end_ns = get_sim_time("ns")

        frame = Ps2Frame(
            direction="h2d",
            data=data,
            parity_ok=parity_ok,
            stop_ok=stop_ok,
            ack_ok=(ack_val == 0),
            start_ns=start_ns,
            end_ns=end_ns,
        )
        self.received_from_host.append(frame)
        return frame

    async def run_responder(self):
        """Continuously listen for Host-to-Device commands and send configured auto-replies."""
        while True:
            frame = await self.receive_from_host()
            replies = self.auto_reply.get(frame.data, [])
            for b in replies:
                await self.send_byte(b)


class Ps2Host:
    """PS/2 host receiving Device-to-Host frames, issuing Inhibit, and sending Host-to-Device commands."""

    def __init__(self, data_pin, clk_pin, timebase: Timebase | None = None):
        self.data = data_pin
        self.clk = clk_pin
        self.time = timebase or Timebase()
        self.received: list[Ps2Frame] = []

    def idle(self):
        self.data.release()
        self.clk.release()

    async def inhibit(self, duration_ns: float = 120_000.0):
        """Pull CLK low for duration_ns to inhibit device transmission, then release."""
        self.clk.open_drain(0)
        await self.time.wait(duration_ns)
        self.clk.open_drain(1)

    async def receive_byte(self, timeout_ns: float | None = None) -> Ps2Frame | None:
        """Receive one 11-bit Device-to-Host byte (sampling DATA on CLK falling edges)."""
        bits: list[int] = []
        start_ns = 0.0
        for idx in range(11):
            if timeout_ns is None:
                await self.clk.falling()
            else:
                await First(self.clk.falling(), _timer_ns(timeout_ns))
                if self.clk.read() != 0:
                    return None
            if idx == 0:
                start_ns = get_sim_time("ns")
            bits.append(self.data.read())
            await self.clk.rising()

        data = sum((bits[1 + i] << i) for i in range(8))
        frame = Ps2Frame(
            direction="d2h",
            data=data,
            parity_ok=(bits[9] == odd_parity(data)),
            stop_ok=(bits[10] == 1),
            ack_ok=True,
            start_ns=start_ns,
            end_ns=get_sim_time("ns"),
        )
        self.received.append(frame)
        return frame

    async def send_byte(self, value: int, inject: Ps2ErrorInjection | None = None) -> bool:
        """Send one byte Host-to-Device via Request-to-Send. Returns True if device ACKed."""
        inj = inject or Ps2ErrorInjection()
        inh_ns = 120_000.0 if inj.inhibit_ns is None else inj.inhibit_ns
        p_bit = odd_parity(value) ^ (1 if inj.bad_parity else 0)
        stop_bit = 0 if inj.bad_stop else 1
        bits = [((value >> i) & 1) for i in range(8)] + [p_bit, stop_bit]

        # 1. Inhibit CLK for >= 100 us
        self.clk.open_drain(0)
        await self.time.wait(inh_ns)
        # 2. Request-to-Send: pull DATA low (Start bit), then release CLK
        self.data.open_drain(0)
        await self.time.wait(10_000.0)
        self.clk.open_drain(1)

        # 3. For each of 10 bits (D0..D7, Parity, Stop): update DATA while CLK is low
        for idx, bit in enumerate(bits):
            await self.clk.falling()
            if inj.data_hold_ns is not None and idx == 1:
                # Violate hold? Actually in H2D, hold is after CLK rising; handled after rising below
                await self.time.wait(10_000.0)
            elif inj.data_setup_ns is not None and idx == 0:
                # Wait almost the entire low pulse before driving DATA -> short setup before CLK rising
                await self.time.wait(max(38_000.0 - inj.data_setup_ns, 5_000.0))
            else:
                await self.time.wait(10_000.0)
            self.data.open_drain(bit)
            await self.clk.rising()
            if inj.data_hold_ns is not None and idx == 0:
                await self.time.wait(inj.data_hold_ns)
                self.data.open_drain(bit ^ 1)

        # Release DATA for ACK (already released if stop_bit == 1)
        self.data.release()

        # 4. Clock 11: sample ACK on falling edge
        await self.clk.falling()
        ack = (self.data.read() == 0)
        await self.clk.rising()
        await self.data.wait_level(1)
        return ack


class Ps2Checker:
    """Passive PS/2 bus decoder and IBM PS/2 Technical Reference timing/protocol checker.

    Rules checked:
    - PS2-CLK-LO:  clock low duration outside [30, 50] us
    - PS2-CLK-HI:  clock high duration outside [30, 50] us
    - PS2-SETUP:   data setup time before sampling edge < 5 us
    - PS2-HOLD:    data hold time after sampling edge < 5 us
    - PS2-START:   start bit != 0 (D2H)
    - PS2-PARITY:  odd parity mismatch
    - PS2-STOP:    stop bit != 1
    - PS2-ACK:     H2D acknowledge bit != 0
    - PS2-INHIBIT: Host RTS CLK-low inhibit duration < 100 us
    """

    def __init__(self, data_pin, clk_pin, report):
        self.data = data_pin
        self.clk = clk_pin
        self.report = report
        self.frames: list[Ps2Frame] = []

    async def run(self):
        eps = 50.0  # 50 ns tolerance for float rounding
        last_data_change: float = 0.0

        # Track DATA changes continuously in a helper coroutine? Or track inline using First!
        # Tracking inline inside our event loop guarantees exact timestamps with zero races.
        prev_clk = self.clk.read()
        prev_data = self.data.read()
        clk_fall_ns: float | None = None
        clk_rise_ns: float | None = None

        mode = "idle"  # "idle", "maybe_d2h", "d2h", "h2d"
        bit_idx = 0
        bits: list[int] = []
        frame_start_ns = 0.0
        last_sample_edge_ns: float | None = None
        check_hold_next = False
        pending_d2h_hi: float | None = None

        while True:
            await First(self.clk.change(), self.data.change())
            now = get_sim_time("ns")
            cur_clk = self.clk.read()
            cur_data = self.data.read()
            clk_changed = (cur_clk != prev_clk)
            data_changed = (cur_data != prev_data)

            if data_changed:
                # Check data hold time after previous sampling edge
                if check_hold_next and last_sample_edge_ns is not None:
                    hold = now - last_sample_edge_ns
                    if hold < DATA_HOLD_MIN_NS - eps:
                        self.report.add(
                            "PS2-HOLD",
                            f"data hold {hold / 1000:.2f} us < min 5.0 us ({mode})",
                        )
                    check_hold_next = False
                last_data_change = now

                # Detect RTS: DATA pulled low while CLK is held low!
                if mode == "inhibit" and cur_clk == 0 and cur_data == 0:
                    pass  # will measure inhibit duration when CLK rises!

            if clk_changed:
                if cur_clk == 0:
                    # CLK falling edge
                    # Check CLK high time if mid-frame (bit_idx > 0); defer for d2h in case this is a Host Inhibit
                    if mode == "h2d" and bit_idx > 0 and clk_rise_ns is not None:
                        t_hi = now - clk_rise_ns
                        if t_hi < CLK_HIGH_MIN_NS - eps or t_hi > CLK_HIGH_MAX_NS + eps:
                            self.report.add(
                                "PS2-CLK-HI",
                                f"CLK high {t_hi / 1000:.2f} us outside [30.0, 50.0] us ({mode})",
                            )
                    elif mode == "d2h" and bit_idx > 0 and clk_rise_ns is not None:
                        pending_d2h_hi = now - clk_rise_ns
                    else:
                        pending_d2h_hi = None

                    clk_fall_ns = now
                    if mode == "idle":
                        # Could be either D2H start (CLK low 30..50 us) OR Host Inhibit (>= 100 us)
                        # Sample DATA now in case it's D2H!
                        d2h_start_bit = cur_data
                        d2h_setup = now - last_data_change
                        frame_start_ns = now
                        mode = "maybe_d2h"
                        bits = [d2h_start_bit]
                        bit_idx = 0
                        # Record tentative sample edge for D2H bit 0
                        last_sample_edge_ns = now
                        check_hold_next = True
                        # Defer setup check until we know it's D2H (not host inhibit!)
                        maybe_d2h_setup = d2h_setup
                    elif mode == "d2h":
                        # Sample next D2H bit on CLK falling edge
                        if last_data_change > 0 and clk_rise_ns is not None and last_data_change >= clk_rise_ns - eps:
                            setup = now - last_data_change
                            if setup < DATA_SETUP_MIN_NS - eps:
                                self.report.add(
                                    "PS2-SETUP",
                                    f"D2H data setup {setup / 1000:.2f} us < min 5.0 us",
                                )
                        bits.append(cur_data)
                        last_sample_edge_ns = now
                        check_hold_next = True
                    elif mode == "h2d":
                        if bit_idx == 10:
                            # Clock 11 falling edge: ACK bit driven by device!
                            bits.append(cur_data)
                            last_sample_edge_ns = now
                            check_hold_next = True
                        else:
                            check_hold_next = False
                else:
                    # CLK rising edge
                    clk_rise_ns = now
                    low_dur = (now - clk_fall_ns) if clk_fall_ns is not None else 0.0

                    if mode == "maybe_d2h":
                        if cur_data == 0 and bits[0] == 1:
                            # Host pulled CLK low while DATA was high, then pulled DATA low (RTS) -> H2D!
                            check_hold_next = False
                            if low_dur < INHIBIT_MIN_NS - eps:
                                self.report.add(
                                    "PS2-INHIBIT",
                                    f"Host RTS inhibit {low_dur / 1000:.2f} us < min 100.0 us",
                                )
                            mode = "h2d"
                            bits = []
                            bit_idx = 0
                            frame_start_ns = now
                        elif low_dur >= INHIBIT_MIN_NS - eps and cur_data == 1:
                            # Pure Host Inhibit (without RTS) -> bus returns to idle cleanly
                            check_hold_next = False
                            mode = "idle"
                            bits = []
                            bit_idx = 0
                        else:
                            # Normal Device-to-Host bit 0!
                            mode = "d2h"
                            if bits[0] != 0:
                                self.report.add("PS2-START", f"D2H start bit is {bits[0]}, expected 0")
                            elif last_data_change > 0 and maybe_d2h_setup < DATA_SETUP_MIN_NS - eps:
                                self.report.add(
                                    "PS2-SETUP",
                                    f"D2H start setup {maybe_d2h_setup / 1000:.2f} us < min 5.0 us",
                                )
                            if low_dur < CLK_LOW_MIN_NS - eps or low_dur > CLK_LOW_MAX_NS + eps:
                                self.report.add(
                                    "PS2-CLK-LO",
                                    f"CLK low {low_dur / 1000:.2f} us outside [30.0, 50.0] us (d2h)",
                                )
                            bit_idx = 1

                    elif mode == "d2h":
                        # Check if Host inhibited mid-frame (CLK held low >= 100 us)
                        if low_dur >= INHIBIT_MIN_NS - eps:
                            check_hold_next = False
                            pending_d2h_hi = None
                            if cur_data == 0:
                                # Mid-frame inhibit transitioned straight into RTS!
                                mode = "h2d"
                                bits = []
                                bit_idx = 0
                                frame_start_ns = now
                            else:
                                # Mid-frame inhibit aborted D2H frame cleanly
                                mode = "idle"
                                bits = []
                                bit_idx = 0
                        else:
                            if pending_d2h_hi is not None:
                                if pending_d2h_hi < CLK_HIGH_MIN_NS - eps or pending_d2h_hi > CLK_HIGH_MAX_NS + eps:
                                    self.report.add(
                                        "PS2-CLK-HI",
                                        f"CLK high {pending_d2h_hi / 1000:.2f} us outside [30.0, 50.0] us (d2h)",
                                    )
                                pending_d2h_hi = None
                            if low_dur < CLK_LOW_MIN_NS - eps or low_dur > CLK_LOW_MAX_NS + eps:
                                self.report.add(
                                    "PS2-CLK-LO",
                                    f"CLK low {low_dur / 1000:.2f} us outside [30.0, 50.0] us (d2h)",
                                )
                            bit_idx += 1
                            if bit_idx == 11:
                                # Complete 11-bit D2H frame!
                                check_hold_next = False
                                data = sum((bits[1 + i] << i) for i in range(8))
                                p_ok = (bits[9] == odd_parity(data))
                                s_ok = (bits[10] == 1)
                                if not p_ok:
                                    self.report.add("PS2-PARITY", f"D2H parity error on 0x{data:02X}")
                                if not s_ok:
                                    self.report.add("PS2-STOP", f"D2H stop bit 0 on 0x{data:02X}")
                                self.frames.append(
                                    Ps2Frame(
                                        direction="d2h", data=data, parity_ok=p_ok, stop_ok=s_ok,
                                        ack_ok=True, start_ns=frame_start_ns, end_ns=now,
                                    )
                                )
                                mode = "idle"
                                bits = []
                                bit_idx = 0

                    elif mode == "h2d":
                        if low_dur < CLK_LOW_MIN_NS - eps or low_dur > CLK_LOW_MAX_NS + eps:
                            self.report.add(
                                "PS2-CLK-LO",
                                f"CLK low {low_dur / 1000:.2f} us outside [30.0, 50.0] us (h2d)",
                            )
                        if bit_idx < 10:
                            # Device samples H2D bits (D0..D7, Parity, Stop) on CLK rising edge
                            if clk_fall_ns is not None and last_data_change >= clk_fall_ns - eps:
                                setup = now - last_data_change
                                if setup < DATA_SETUP_MIN_NS - eps:
                                    self.report.add(
                                        "PS2-SETUP",
                                        f"H2D data setup {setup / 1000:.2f} us < min 5.0 us",
                                    )
                            bits.append(cur_data)
                            last_sample_edge_ns = now
                            check_hold_next = True
                            bit_idx += 1
                        else:
                            # End of clock 11 (ACK clock) -> finish H2D frame!
                            check_hold_next = False
                            data = sum((bits[i] << i) for i in range(8))
                            p_ok = (bits[8] == odd_parity(data))
                            s_ok = (bits[9] == 1)
                            a_ok = (bits[10] == 0)
                            if not p_ok:
                                self.report.add("PS2-PARITY", f"H2D parity error on 0x{data:02X}")
                            if not s_ok:
                                self.report.add("PS2-STOP", f"H2D stop bit 0 on 0x{data:02X}")
                            if not a_ok:
                                self.report.add("PS2-ACK", f"H2D missing ACK on 0x{data:02X}")
                            self.frames.append(
                                Ps2Frame(
                                    direction="h2d", data=data, parity_ok=p_ok, stop_ok=s_ok,
                                    ack_ok=a_ok, start_ns=frame_start_ns, end_ns=now,
                                )
                            )
                            mode = "idle"
                            bits = []
                            bit_idx = 0

            prev_clk = cur_clk
            prev_data = cur_data
