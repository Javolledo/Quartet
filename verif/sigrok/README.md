# Independent protocol judge (sigrok)

Runs one bench test with waveforms, extracts only the protocol pins from `bench.levels` into a VCD with real signal names, fails on unknown wire levels (`x` or disallowed `z`), and compares the full ordered `sigrok-cli` output with `==`.

## Setup and run

```sh
docker build -t quartet-sigrok verif/sigrok/
python3 -m venv verif/sigrok/sim_build/venv
verif/sigrok/sim_build/venv/bin/pip install pywellen
verif/sigrok/sim_build/venv/bin/python verif/sigrok/judge.py spi --raw
verif/sigrok/sim_build/venv/bin/python verif/sigrok/judge.py --all --bad
```

The container runs `sigrok-cli`, so its options come right after the name. What a decoder needs, and a file read by hand:

```sh
docker run --rm quartet-sigrok -P spi --show
docker run --rm -v "$PWD:/work:ro" quartet-sigrok -i /work/wires.vcd -I vcd -P spi:clk=sck:mosi=mosi:miso=miso:cs=cs -A spi
```

Add protocols in `cases.py` (folder, test filter, pins, decoder, exact expected sequence, single-bit bad control). `kind="i2s"` in `judge.py` compares any list of names.

## Versions

Debian trixie container (`quartet-sigrok`): `sigrok-cli 0.7.2`, `libsigrok 0.5.2`, `libsigrokdecode 0.5.3`. All `decoders/` come from official `libsigrokdecode` commit `71f4514430` (checked by SHA256, loaded via `SIGROKDECODE_DIR`) because 0.5.3 predates the PS/2 off-by-one fix (`4370348c4f`).

## Scope

Proves independent decoders read the exact frames, bytes, addresses, ACKs, parity, and CRCs in order with no errors. Does not prove electrical margins, setup/hold timing, or untested modes.

## Decoder limits and bugs

- **eth10**: no 10BASE-T or Manchester Ethernet decoder exists in `libsigrokdecode`.
- **swd**: `strict_start=yes` still crashes in `swd/pd.py` on the first `LINERESET` (`reset_state()` calls `put_python_data()` before `apdp` exists); default `strict_start=no` passes.
