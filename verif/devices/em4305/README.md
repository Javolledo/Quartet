# EM4305 command link

Run `python verif/devices/em4305/test_device.py` with cocotb and Icarus.
Import from `devices.em4305.device`. Start listeners before sending. Times are ns.
Both wires are push-pull with idle pull-downs, no pull-ups. MOD high stops RF (DS Fig.10).
The optional reply wire is the digital tag modulator, high when on (DS Fig.14).
`Config(carrier=True)` replaces MOD with gated square RF, low during stops, as in sigrok.
In that mode keep RF running between commands with `await tx.field(True, cycles)`.

- `cfg = Config(hz=125000, first=55, on=18, off=18, divider=32, encoding="biphase")`
- `tx = Transmitter(wire, cfg, Timebase(ppm=200, jitter_ns=50))` uses common.Timebase.
- `await tx.send(Command(WRITE, address=9, data=0x12345678))` or `await tx.send_bits(bits)`.
- `await Receiver(wire, cfg).receive(timeout_ns=None)` returns a comparable Command.
  Timeout covers the first stop. Bad frames raise FrameError. READ takes an address.
  LOGIN, PROTECT and DISABLE take only data (all ones for DISABLE). Words are LSB first.
- `Reader(wire, reply, cfg, timebase).exchange(cmd, timeout_ns=20000000)` returns a Reply.
- `Tag(wire, reply, cfg, timebase).answer(Reply(True, 42), timeout_ns=None, pause_ns=None)`
  returns the Command. Await both concurrently. Use Reply() for OK, Reply(False) for ERR,
  None for successful Disable. DS Table 4 and Fig.12 give typical pauses at 125 kHz.
- Spawn `Checker(wire, report, cfg, reply=None, timeout_ns=20000000).run()`.
  Compare `checker.commands` and `checker.replies`, then call `report.clean()`. Violations cite sources.

## Timing and format from EM Microelectronic [DS] v6.0 and [AN] 604010 v1.0

- RF 100–150 kHz (DS Table 2). First stop 32–100 clocks (AN p.1 step 1).
- First bit zero (DS p.8 Forward Link). One keeps RF on for 32 clocks. Zero uses 17–18 on
  and 14–23 off (AN p.1, DS p.9). These are reader recommendations. The checker allows
  ±0.5 clock per measured interval (cfg.tolerance). A final Read one has no stop.
- DS Tables 11–12 and Figs.11–12 give codes, parity, reserved bits, lengths and stop.
  DS pp.10–11 give OK/ERR and Disable. The reply timeout is a bench choice.
- DS Tables 8–9 and Fig.14 give manchester or biphase at RF/8, /16, /32, /40 (330 pF), /64.
- Scripted replies only. No EEPROM, access policy, Default Read stream, delayed ON or coil model.

Set EM4305_VCD to save RF. Set EM4305_PD to local [pd.py] to replay VCD edges without sigrok-cli.
It matched five frames and missed the final one of Read 8. Its byte labels reverse bit order.

[DS]: https://www.emmicroelectronic.com/sites/default/files/products/datasheets/4205-4305-DS-01.pdf
[AN]: https://www.emmicroelectronic.com/sites/default/files/products/datasheets/an604010.pdf
[pd.py]: https://github.com/sigrokproject/libsigrokdecode/blob/71f451443029322d57376214c330b518efd84f88/decoders/em4305/pd.py
