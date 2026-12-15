"""Write THIRD-PARTY-NOTICES.txt: the licences of the Python and packages the apps bundle.

    python3 tools/make_notices.py <site-packages folder> [<Python's LICENSE.txt>]

Run it on a built app's site-packages (the Windows one has the most packages: the Mac app, Docker
and Linux bundle a subset), then commit the result. The builds copy it next to LICENSE.
"""
import pathlib
import re
import sys

HEAD = """Third-party notices for Astro Session Downloader

Astro Session Downloader is MIT licensed (see LICENSE). Its apps bundle the software below, each
under its own licence. Not every build has every package: the Windows tray and window packages
(pystray, Pillow, pywebview and their helpers) are only in the Windows app.
"""


def field(meta: str, name: str) -> str:
    m = re.search(rf"^{name}: (.+)$", meta, re.M)
    return m.group(1).strip() if m else ""


def main(site: str, python_licence: str = "") -> str:
    out = [HEAD]
    if python_licence:
        out += ["=" * 78, "Python (python-build-standalone)", "=" * 78, "",
                pathlib.Path(python_licence).read_text(errors="replace").strip(), ""]
    for info in sorted(pathlib.Path(site).glob("*.dist-info"), key=lambda p: p.name.lower()):
        meta = (info / "METADATA").read_text(errors="replace")
        name, version = field(meta, "Name"), field(meta, "Version")
        if name.lower() == "pip":
            continue
        lic = field(meta, "License-Expression") or field(meta, "License")
        url = field(meta, "Home-page") or (re.findall(r"^Project-URL: [^,]+, (.+)$", meta, re.M) or [""])[0]
        texts = sorted(p for p in info.rglob("*") if p.is_file() and re.match(r"(LICEN[CS]E|COPYING|NOTICE)", p.name, re.I))
        out += ["=" * 78, f"{name} {version}" + (f"  ({lic})" if lic and len(lic) < 60 else ""), url, "=" * 78, ""]
        out += [t.read_text(errors="replace").strip() + "\n" for t in texts] or [f"Licence: {lic}\n"]
    return "\n".join(out).rstrip() + "\n"


if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parent.parent
    (root / "THIRD-PARTY-NOTICES.txt").write_text(main(*sys.argv[1:3]))
    print("Wrote", root / "THIRD-PARTY-NOTICES.txt")
