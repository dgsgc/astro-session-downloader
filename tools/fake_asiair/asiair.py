#!/usr/bin/env python3
"""Drive the pretend ASIAIR, inside its container (docker exec <name> asiair ...):

  asiair frames [N] [--target T] [--seconds S]   save N more light frames now (default 3)
  asiair flats [N]                               save N flats
  asiair guide                                   a plan is running: guiding events flow
  asiair finish                                  the plan ends: the guide camera stops
  asiair idle                                    no plan
  asiair list                                    what's on the share
"""
import os
import sys
import time

ROOT = "/emmc"
STATE = "/run/asiair-state"


def save(kind: str, n: int, target: str, seconds: float):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if kind == "light":
        folder = os.path.join(ROOT, "Plan", "Light", target)
        existing = len(os.listdir(folder)) if os.path.isdir(folder) else 0
        name = lambda i: f"Light_{target}_{seconds:.1f}s_Bin1_2600MC_gain100_{stamp}_-10.0C_{i:04d}.fit"
    else:
        folder = os.path.join(ROOT, "Plan", "Flat")
        existing = len(os.listdir(folder)) if os.path.isdir(folder) else 0
        name = lambda i: f"Flat_170.0ms_Bin1_2600MC_gain100_{stamp}_{i:04d}.fit"
    os.makedirs(folder, exist_ok=True)
    for i in range(existing + 1, existing + n + 1):
        path = os.path.join(folder, name(i))
        with open(path, "wb") as f:
            f.write(b"SIMPLE  =                    T" + b" " * 50)    # a FITS-like start
            f.write(os.urandom(2 * 1024 * 1024))                     # 2 MB of "pixels"
        print("saved", os.path.relpath(path, ROOT))


def main(a):
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, rest = a[0], a[1:]
    def opt(name, default):
        if name in rest:
            i = rest.index(name)
            v = rest[i + 1]
            del rest[i:i + 2]
            return v
        return default
    if cmd in ("frames", "flats"):
        target = opt("--target", "ASD Test")
        seconds = float(opt("--seconds", "10"))
        n = int(rest[0]) if rest else 3
        save("light" if cmd == "frames" else "flat", n, target, seconds)
    elif cmd in ("guide", "finish", "idle"):
        with open(STATE, "w") as f:
            f.write({"guide": "guiding", "finish": "finished", "idle": "idle"}[cmd])
        print("plan:", {"guide": "running (guiding)", "finish": "finished", "idle": "none"}[cmd])
    elif cmd == "list":
        for d, _, files in os.walk(ROOT):
            for f in sorted(files):
                print(os.path.relpath(os.path.join(d, f), ROOT))
    else:
        sys.exit(f"unknown command {cmd!r}: see asiair --help")


if __name__ == "__main__":
    main(sys.argv[1:])
