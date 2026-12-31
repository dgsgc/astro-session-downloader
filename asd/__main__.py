"""Command line.

    python -m asd                 run the background service and the settings page (default)
    python -m asd run             download now, then exit
    python -m asd run --check     show what a download would do, copy nothing
    python -m asd shares HOST     list an ASIAIR's network shares

Options: --config FILE (default: the settings file in your user folder, see config.default_dir),
--port N, --no-browser. In a container: ASD_HOST (the address to listen on) and
ASD_CHANGES_FROM_LAN=1 (allow changes from other computers) override [web] in the settings;
ASD_ALLOWED_HOSTS lists other names the page answers to, such as a reverse proxy's.
"""

import argparse
import logging
import logging.handlers
import os
import signal
import sys
import threading
import webbrowser

from . import __version__
from . import config as config_mod
from . import engine, notify, sources
from .service import Service


def _logging(state_dir: str, verbose: bool):
    os.makedirs(state_dir, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for noisy in ("smbprotocol", "smbclient", "spnego"):    # a line per SMB message otherwise
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # on Windows every normal end of an SMB connection logs "socket aborted by peer ... treating as EOF"
    logging.getLogger("smbprotocol.transport").setLevel(logging.ERROR)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(os.path.join(state_dir, "asd.log"), maxBytes=2_000_000,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if verbose or (sys.stderr is not None and sys.stderr.isatty()):   # pythonw has no stderr
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="asd", description="Astro Session Downloader")
    ap.add_argument("--config", help="settings file")
    ap.add_argument("--version", action="version", version=f"Astro Session Downloader {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="background service and settings page (default)")
    s.add_argument("--port", type=int)
    s.add_argument("--no-browser", action="store_true", help="don't open the settings page on first run")
    r = sub.add_parser("run", help="download now")
    r.add_argument("--check", action="store_true", help="show what would be copied; copy nothing")
    sh = sub.add_parser("shares", help="list an ASIAIR's network shares")
    sh.add_argument("host")
    g = sub.add_parser("grade", help="grade the light frames in a folder (and the folders inside it)")
    g.add_argument("folder")
    g.add_argument("--report", metavar="FILE.html", help="also save the Frame quality report there")
    cv = sub.add_parser("coverage", help=argparse.SUPPRESS)       # a test with Astro Target Planner
    cv.add_argument("--scan", action="store_true", help="note the frames already in the download folder")
    args = ap.parse_args(argv)

    home = config_mod.default_dir()
    cfg_path = args.config or os.path.join(home, "config.toml")
    state_dir = os.path.dirname(os.path.abspath(cfg_path))

    if args.cmd == "shares":
        try:
            names = sources.list_shares(args.host)
        except sources.Offline:
            print(f"Nothing answered at {args.host}. Is the ASIAIR on, and on the same network?")
            return 1
        except sources.OpenFailed as e:
            print(f"Couldn't list them: {e}")
            return 1
        print("\n".join(names) if names else "No shares found.")
        return 0

    if args.cmd == "grade":
        from . import grade, report
        os.makedirs(state_dir, exist_ok=True)
        last = [0.0]

        def progress(done, total, where):
            import time
            if time.time() - last[0] > 1 or done == total:
                last[0] = time.time()
                print(f"\r  {done} of {total} frames", end="", flush=True)
        try:
            res = grade.grade_tree(args.folder, state_dir, progress)
        except ValueError as e:
            print(e)
            return 1
        print()
        root = ""
        for s in grade.sessions(state_dir, root):
            if s["key"] not in res["keys"]:
                continue
            print(f"\n{s['title']}: {s['frames']} frames, " + (f"{s['check']} to check" if s["check"] else "none to check" if s["trailed"] else "all look fine")
                  + (" (stars slightly trailed all through)" if s["trailed"] else ""))
            folder, store = grade.resolve(state_dir, root, s["key"])
            for r in sorted(grade.load_grades(folder, store).values(), key=lambda r: r.date_obs):
                if r.flag:
                    print(f"  {r.file}  ({r.reason})")
        print(f"\nGraded {res['frames']} frames in {res['folders']} folders: {res['check']} to check. "
              "Nothing was changed or written in your folders.")
        if args.report:
            with open(args.report, "w", encoding="utf-8") as f:
                f.write(report.build(state_dir, root, res["keys"]))
            print(f"Report: {args.report}")
        return 0

    if args.cmd == "coverage":
        from . import coverage
        cfg = config_mod.load(cfg_path)
        if args.scan:
            n = coverage.scan(state_dir, cfg.download_root, lambda n: print(f"\r  {n} frames", end="", flush=True))
            print(f"\r  {n} frames noted")
        out = coverage.write(state_dir, cfg.download_root)
        print(out or "No frames noted yet.")
        return 0

    if args.cmd == "run":
        _logging(state_dir, True)
        try:
            cfg = config_mod.load(cfg_path)
        except FileNotFoundError:
            print(f"No settings yet. Start the app (python -m asd) to set it up, or create {cfg_path}")
            return 1
        except config_mod.ConfigError as e:
            print(f"Settings problem: {e}")
            return 1
        res = engine.Run(cfg, state_dir, check=args.check,
                         notify=lambda x: notify.send(cfg.notify, x)).run()
        print(f"\n{res.title}")
        for line in res.lines:
            print(f"  {line}")
        if args.check:
            for p in res.plan:
                print(f"  {p.folder}/  {p.new} new, {p.already} already there  ({p.rig})")
        return 0 if res.result in ("ok", "idle", "check") else 1

    # serve
    _logging(state_dir, False)
    svc = Service(cfg_path, state_dir)
    first_run = not os.path.exists(cfg_path)
    web = svc.cfg.web if svc.cfg else config_mod.Web()
    port = getattr(args, "port", None) or web.port
    host = os.environ.get("ASD_HOST") or web.host        # the Docker image listens on 0.0.0.0
    from .web import serve
    try:
        httpd = serve(svc, host, port)
    except OSError as e:
        logging.error("couldn't open the settings page on port %s: %s", port, e)
        print(f"Port {port} is busy: is Astro Session Downloader already running? Open http://localhost:{port}")
        return 1
    url = f"http://localhost:{port}"
    logging.info("Astro Session Downloader %s: settings page at %s, settings in %s", __version__, url, cfg_path)
    print(f"Astro Session Downloader {__version__}: {url}")
    if first_run and not getattr(args, "no_browser", False):
        webbrowser.open(url)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *a: stop.set())
        except (ValueError, OSError):
            pass
    try:
        svc.scheduler_loop(stop)
    finally:
        httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
