#!/usr/bin/env python3
"""Run Quartet against the real Linux kernel (vhci_hcd for USB, TAP for 10BASE-T).

Usage:
    python3 verif/linux/run.py --case usb_full_cdc
    python3 verif/linux/run.py --case usb_keyboard
    python3 verif/linux/run.py --case eth10_linux
    python3 verif/linux/run.py --all
    python3 verif/linux/run.py --case usb_full_cdc --chip rtl
    python3 verif/linux/run.py --case usb_full_cdc --bad
    python3 verif/linux/run.py --case usb_full_cdc --usb-source head
"""
from argparse import ArgumentParser
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = ("usb_full_cdc", "usb_keyboard", "eth10_linux")
IMAGE = "quartet-linux"


def _make_shadow_repo(src_root):
    """Create a temporary workspace with read-only links and a private bench/sim_build."""
    tmp = Path(tempfile.mkdtemp(prefix="quartet-linux-"))
    for item in ("src", "sw", "examples", ".git"):
        if (src_root / item).exists():
            (tmp / item).symlink_to(src_root / item)
    verif = tmp / "verif"
    verif.mkdir()
    for item in (src_root / "verif").iterdir():
        if item.name == "bench":
            bench = verif / "bench"
            bench.mkdir()
            for bitem in item.iterdir():
                if bitem.name == "sim_build" or bitem.name == "__pycache__":
                    continue
                if bitem.is_dir():
                    (bench / bitem.name).symlink_to(bitem)
                else:
                    shutil.copy2(bitem, bench / bitem.name)
        else:
            (verif / item.name).symlink_to(item)
    return tmp


def _ensure_modules():
    for mod in ("vhci-hcd", "cdc_acm", "usbhid", "tun"):
        subprocess.run(["modprobe", mod], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def run_native(args):
    _ensure_modules()
    shadow = _make_shadow_repo(ROOT)
    try:
        cases = list(CASES) if args.all else [args.case]
        failures = 0
        for case in cases:
            env = os.environ.copy()
            env["CHIP"] = args.chip
            env["USB_SOURCE"] = args.usb_source
            env["LINUX_SEED"] = str(args.seed)
            env["LINUX_LONG"] = str(int(args.long))
            env["COCOTB_TEST_FILTER"] = f"\\.{case}$"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            cmd = [sys.executable, "-B", str(shadow / "verif/bench/run.py"), str(shadow / "verif/linux")]
            if args.bad:
                cmd.append("--bad")
            print(f"\n=== {case} (chip={args.chip} usb_source={args.usb_source} bad={int(args.bad)}) ===", flush=True)
            res = subprocess.run(cmd, env=env, check=False)
            if args.bad:
                if res.returncode == 0:
                    print(f"FAIL negative control: {case} passed despite planted error", flush=True)
                    failures += 1
                else:
                    print(f"PASS negative control: {case} caught planted error", flush=True)
            elif res.returncode != 0:
                failures += 1
        return 1 if failures else 0
    finally:
        shutil.rmtree(shadow, ignore_errors=True)


def run_docker(args):
    if args.build or subprocess.run(["docker", "image", "inspect", IMAGE],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
        subprocess.check_call(["docker", "build", "-t", IMAGE, str(HERE)])
    inner = ["python3", "/repo/verif/linux/run.py", "--native",
             "--chip", args.chip, "--usb-source", args.usb_source, "--seed", str(args.seed)]
    if args.all:
        inner.append("--all")
    else:
        inner += ["--case", args.case]
    for option in ("bad", "long"):
        if getattr(args, option):
            inner.append("--" + option)
    cmd = ["docker", "run", "--rm", "--privileged", "-e", "LINUX_COUNTS", "-v", f"{ROOT}:/repo:ro", IMAGE, *inner]
    return subprocess.run(cmd, check=False).returncode


def main():
    parser = ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--case", choices=CASES)
    group.add_argument("--all", action="store_true")
    parser.add_argument("--chip", choices=("model", "rtl"), default="model")
    parser.add_argument("--usb-source", choices=("head", "work"), default="work", help="the files as they are, or those of the last commit")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bad", action="store_true", help="plant an error and require the check to catch it")
    parser.add_argument("--long", action="store_true", help="64 KiB through the serial port, 300 pings and 300 messages of UDP")
    parser.add_argument("--native", action="store_true", help="run directly on this Linux kernel")
    parser.add_argument("--build", action="store_true", help="rebuild the Docker image first")
    args = parser.parse_args()
    if args.native:
        return run_native(args)
    return run_docker(args)


if __name__ == "__main__":
    raise SystemExit(main())
