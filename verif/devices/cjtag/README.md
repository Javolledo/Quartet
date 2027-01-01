# cJTAG Star-2 OScan1, one TAP

Use pins (TCKC, TMSC) in this order. TCKC is probe-driven, idle high with pull-up.
TMSC is bidirectional push-pull with a pull-up offline and a keeper online [M §4, Table 1].
On wires.v use pull=1 and rise_ns=10000 to hold a zero through the tested high phases.
Use separate common.Timebase(ppm, jitter_ns, seed) clocks. Times below are ns.

- Transmitter (alias Controller) takes (pins, time, period=200, high=None). Default duty 50%.
  Await activate(long=False), then scan(value, width, ir=False, pause_at=None) from Idle.
  It returns TDO as an integer, LSB first. pulse(tms, tdi=0) returns one bit. reset() sends 111110.
- Target(pins, time, idcode=0x12345001, ir_width=4, data_width=8, delay=12, disable=10, online=False).
  Local IR choices are 1 for IDCODE on reset, 2 for writable data, otherwise one-bit BYPASS.
- Receiver(pins, online=False) and Checker(pins, report, enables=None, online=False) are passive.
  Start each listener and Target with run() before activation. online=True starts in OScan1 Idle.
  Await receive() for (ir/dr, width, TDI, TDO) or compare scans. Call Checker.finish() at trace end.
  Pass enables=(probe_en, target_en) signal handles for ownership, same-level launches and release.

## Checked profile from public sources (full IEEE 1149.7 text not used)

- ESC [P Tables 7, 16] counts TMSC edges while high. 4–5 deselect, 6–7 select at packet
  boundaries, ≥8 reset. Custom escapes are unsupported. ACT requires complete selection.
- OAC, EC, CP [M §3.2] are C, 8, 0 hex in 12 clocks, LSB first. Long form uses EC=0,
  GLOBAL=9<<19 (only SCNFMT set), CP=0 in 36 clocks [P Tables 8–10, N Table 56-9].
- PACKET, TURN [M §3.3] sample probe nTDI, probe TMS and target TDO on successive rises.
  IR-CAP [V §§3.12–3.12.1] checks the available low bits of Capture-IR against 01.
- PERIOD ≥100, HIGH and LOW ≥40, input SETUP ≥7 and HOLD ≥2 at both edges [T §6.13.7.2.1, 1–4].
  VALID 6–20 after falling, DISABLE ≤20 after rising [T §6.13.7.2.2, 2 and 5].
  Tested 1–10 MHz TCKC, three clocks per TAP bit, ±1000 ppm and jitter below the rate limit.
- No multidrop, other scan formats, transport, hot-connect qualification or full global registers.

From the root set `D=verif/devices/cjtag`. Run `CJTAG_VCD=1 python "$D/run.py"`, then
`python "$D/replay.py" "$D/sim_build/sigrok/decoders"` with [sigrok](https://github.com/sigrokproject/libsigrokdecode/tree/71f451443029322d57376214c330b518efd84f88).
Use its checkout in `$D/sim_build/sigrok`. Python callbacks replace sigrok-cli. All 18 unpaused scans matched in both directions.

[M](https://s3-eu-west-1.amazonaws.com/downloads-mips/mips-documentation/login-required/mips_cjtag_adapter_users_manual.pdf) MIPS cJTAG Adapter rev 01.00 ·
[P](https://patents.google.com/patent/US7992065B2/en) US7992065B2 ·
[N](https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/mpc5xxx/19572/1/MPC5777CRM%2C%20MPC5777C%20Reference%20Manual.pdf) MPC5777C rev 8 ·
[V](https://ww1.microchip.com/downloads/en/DeviceDoc/VMDS-10297.pdf) VSC8486-11 rev 4.4 ·
[T](https://www.ti.com/lit/ds/symlink/tms320f2800157.pdf) TI SPRSP68D
