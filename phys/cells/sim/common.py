"""Helpers shared by the ngspice scripts. Runs inside the tools container.

PDK_ROOT must point at a checkout of IHP-Open-PDK that holds ihp-sg13cmos5l and ihp-sg13g2
(run.sh sets it). Temperature is set with ".option temp": the PSP/OSDI models ignore ".temp".
"""
import os, re, subprocess, tempfile, concurrent.futures as cf

PDK_ROOT = os.environ["PDK_ROOT"]
PDK = "ihp-sg13cmos5l"
MODELS = f"{PDK_ROOT}/{PDK}/libs.tech/ngspice/models"
OSDI = f"{PDK_ROOT}/{PDK}/libs.tech/ngspice/osdi"
STDCELL = f"{PDK_ROOT}/{PDK}/libs.ref/sg13cmos5l_stdcell/spice/sg13cmos5l_stdcell.spice"
JOBS = int(os.environ.get("JOBS", "4"))
CORNERS = ["tt", "ss", "ff", "sf", "fs"]          # sf = slow n, fast p in the IHP naming


def header(corner, temp, vdd, mismatch=False, seed=1, stdcell=True):
    lib = f"mos_{corner}" + ("_mismatch" if mismatch else "")
    return (f".lib {MODELS}/cornerMOSlv.lib {lib}\n"
            + (f".include {STDCELL}\n" if stdcell else "") +
            f".option temp={temp} seed={seed}\n"
            f".param vdd={vdd}\n"
            "vvdd vdd 0 {vdd}\nvvss vss 0 0\n")


def run(deck, keep=None):
    """Run one deck, return {name: float} for every 'name = value' line that ngspice prints."""
    d = tempfile.mkdtemp(prefix="ngs")
    with open(f"{d}/.spiceinit", "w") as f:
        for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar"):
            f.write(f"osdi '{OSDI}/{m}.osdi'\n")
    with open(f"{d}/t.sp", "w") as f:
        f.write(deck)
    if keep:
        with open(keep, "w") as f:
            f.write(deck)
    p = subprocess.run(["ngspice", "-b", "t.sp"], cwd=d, capture_output=True, text=True)
    out = p.stdout + p.stderr
    res = {}
    for m in re.finditer(r"^\s*([\w.#\[\]()]+)\s+=\s+([-+0-9.eE]+)", out, re.M):
        try:
            res[m.group(1).lower()] = float(m.group(2))
        except ValueError:
            pass
    bad = [l for l in out.splitlines() if re.search(r"\berror\b|singular|no such|unknown subckt|aborted|Timestep too small", l, re.I)]
    res["_errors"] = bad[:5]
    res["_failed_meas"] = re.findall(r"^Error: measure\s+(\w+)|meas\w* (\w+) failed", out, re.M | re.I)
    subprocess.run(["rm", "-rf", d])
    return res


def run_many(decks):
    with cf.ThreadPoolExecutor(JOBS) as ex:
        return list(ex.map(run, decks))


def fmt(x, unit="", scale=1.0, nd=3):
    return "fail" if x is None else f"{x * scale:.{nd}g}{unit}"
