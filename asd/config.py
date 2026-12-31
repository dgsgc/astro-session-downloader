"""Settings, kept in a small TOML file (see config.example.toml). The settings page writes it too."""

import dataclasses
import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import List, Optional

DEFAULT_LAYOUT = "{target}_{scope}/{night}"
_NIGHT = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]?[0-9]|2[0-3]):([0-5][0-9])$")


class ConfigError(ValueError):
    pass


@dataclass
class Rig:
    name: str = "ASIAIR"
    scope: str = ""             # short telescope name for folder names; defaults to the rig name
    host: str = ""              # IP address or name (asiair.local)
    share: str = "EMMC Images"  # the ASIAIR's built-in storage
    username: str = ""          # empty = guest, the ASIAIR default
    password: str = ""
    path: str = ""              # read from this folder instead (a share the computer already mounted)
    enabled: bool = True
    device: str = "asiair"      # asiair, seestar, ekos, stc or other (see devices.py)
    folder: str = ""            # only read this folder inside the share (empty = all of it)
    since: str = ""             # leave frames from nights before this one (YYYY-MM-DD) on the device; empty = copy all

    @property
    def scope_or_name(self) -> str:
        return self.scope or self.name


@dataclass
class Schedule:
    enabled: bool = True
    at: str = "08:00"               # daily download time, local
    catchup_until: str = "18:00"    # if the computer was off or asleep at `at`, run when it's back, until this time
    early: bool = True              # start before `at` once every rig has finished for the night
    plan_signal: bool = True        # listen to each ASIAIR's guiding for its plan finishing
    latitude: Optional[float] = None    # your site, for dawn (decimal degrees, north +)
    longitude: Optional[float] = None   # east +


@dataclass
class Wait:
    quiet_minutes: float = 10       # a rig is finished once its frames haven't changed for this long
    poll_seconds: float = 60
    timeout_minutes: float = 60     # give up on a rig that's still saving frames after this long


@dataclass
class Copy:
    retries: int = 2                # extra tries for a frame that fails (usually a Wi-Fi drop)
    retry_seconds: float = 30
    flats: bool = False             # also copy flats and dark flats, into a Flats folder in each session
    grade: bool = False             # extra: measure each light frame copied and flag poor ones (grades.csv)
    coverage: bool = False          # write atp-coverage.json for Astro Target Planner (a test for now)


@dataclass
class Notify:
    desktop: bool = True            # alert on this computer
    ntfy_url: str = ""              # e.g. "https://ntfy.sh/a-long-random-topic-name" (free phone app)
    discord_webhook: str = ""
    only_problems: bool = False     # True: phone/chat only when something needs a look
    attach_report: bool = False     # send the Frame quality report (with previews) to ntfy and Discord
    rig_low_gb: float = 10          # remind me to clear a device once it has less than this free (0: never)
    check_updates: bool = True      # once a day, ask GitHub whether a newer version is out


@dataclass
class Web:
    host: str = "127.0.0.1"         # "0.0.0.0": other devices at home can see the view-only status page
    port: int = 8090
    changes_from_lan: bool = False  # True, with the above: other computers get the whole page, settings included


@dataclass
class Config:
    download_root: str = ""
    volume_path: str = ""           # the external drive, if download_root is on one
    folder_layout: str = DEFAULT_LAYOUT
    min_free_gb: float = 20
    rigs: List[Rig] = field(default_factory=list)
    schedule: Schedule = field(default_factory=Schedule)
    wait: Wait = field(default_factory=Wait)
    copy: Copy = field(default_factory=Copy)
    notify: Notify = field(default_factory=Notify)
    web: Web = field(default_factory=Web)
    path: str = ""                  # where this config was loaded from (not saved)

    def problems(self) -> List[str]:
        """What still needs filling in before a download can run."""
        from . import devices
        out = []
        if not self.download_root:
            out.append("Choose a download folder.")
        if not [r for r in self.rigs if r.enabled]:
            out.append("Add at least one ASIAIR or other device.")
        for r in self.rigs:
            if r.enabled and devices.get(r.device).http:
                if not r.host:
                    out.append(f"{r.name}: needs an address.")
            elif r.enabled and not (r.path or (r.host and r.share)):
                out.append(f"{r.name}: needs an address and a share.")
        names = [r.name for r in self.rigs]
        if len(set(names)) != len(names):
            out.append("Each device needs a different name.")
        return out


def _build(cls, raw: dict, where: str):
    known = {f.name: f for f in dataclasses.fields(cls)}
    args = {}
    for k, v in raw.items():
        if k not in known:
            raise ConfigError(f"{where}: unknown setting '{k}'")
        args[k] = v
    try:
        return cls(**args)
    except TypeError as e:
        raise ConfigError(f"{where}: {e}")


def from_dict(raw: dict, path: str = "") -> Config:
    raw = dict(raw)
    sections = {"schedule": Schedule, "wait": Wait, "copy": Copy, "notify": Notify, "web": Web}
    kw = {}
    for name, cls in sections.items():
        kw[name] = _build(cls, raw.pop(name, {}) or {}, f"[{name}]")
    rigs = [_build(Rig, r, f"[[rig]] {i + 1}") for i, r in enumerate(raw.pop("rig", []) or [])]
    cfg = _build(Config, raw, "settings")
    cfg.rigs = rigs
    for name in sections:
        setattr(cfg, name, kw[name])
    cfg.path = path
    for t in (cfg.schedule.at, cfg.schedule.catchup_until):
        if not _TIME.match(t):
            raise ConfigError(f"[schedule]: '{t}' is not a time like 08:00")
    s = cfg.schedule
    for v, lim, what in ((s.latitude, 90, "latitude"), (s.longitude, 180, "longitude")):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not -lim <= v <= lim):
            raise ConfigError(f"[schedule]: {what} must be a number between -{lim} and {lim}")
    if (s.latitude is None) != (s.longitude is None):
        raise ConfigError("[schedule]: give both latitude and longitude, or neither")
    from . import devices
    for r in cfg.rigs:
        if not r.name.strip():
            raise ConfigError("Every device needs a name.")
        if r.device == "stellavita":        # removed in 1.0.1; its folders are plain FITS
            r.device = "other"
        if r.device not in devices.DEVICES:
            raise ConfigError(f"{r.name}: unknown device '{r.device}' (use one of: {', '.join(devices.keys())})")
        r.folder = r.folder.strip().strip("/\\").replace("\\", "/")
        r.since = str(r.since or "").strip()
        if r.since and not _NIGHT.match(r.since):
            raise ConfigError(f"{r.name}: '{r.since}' is not a date like 2026-12-24")
    cfg.download_root = os.path.expanduser(cfg.download_root)
    cfg.volume_path = os.path.expanduser(cfg.volume_path)
    for r in cfg.rigs:
        r.path = os.path.expanduser(r.path.strip())
        if r.path and not os.path.isabs(r.path):
            raise ConfigError(f"{r.name}: “Or read from a folder instead” needs the full path of a share "
                              "this computer has already mounted, like /Volumes/ASIAIR or Z:\\. "
                              "Leave it empty to use the address and share.")
    return cfg


def load(path: str) -> Config:
    with open(path, "rb") as f:
        try:
            raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}")
    cfg = from_dict(raw, path)
    # Off for new installs, whose settings file always says so. A file that doesn't mention grading is
    # from an install where it was on by default (1.1.0, 1.1.1) or older: updating mustn't turn it off.
    if "grade" not in (raw.get("copy") or {}):
        cfg.copy.grade = True
    return cfg


def to_dict(cfg: Config) -> dict:
    d = dataclasses.asdict(cfg)
    d.pop("path", None)
    d["rig"] = d.pop("rigs")
    return d


# --- Writing (only the simple types used here) -----------------------------------------

def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{s}"'


def dumps(cfg: Config) -> str:
    d = to_dict(cfg)
    lines = ["# Astro Session Downloader settings. The settings page writes this file;",
             "# you can also edit it by hand (see config.example.toml for every option).", ""]
    rigs = d.pop("rig")
    tables = {k: d.pop(k) for k in ("schedule", "wait", "copy", "notify", "web")}
    for k, v in d.items():
        lines.append(f"{k} = {_val(v)}")
    for name, table in tables.items():
        lines += ["", f"[{name}]"] + [f"{k} = {_val(v)}" for k, v in table.items() if v is not None]
    for r in rigs:
        # since only when it's set: versions before 1.2 refuse a setting they don't know.
        lines += ["", "[[rig]]"] + [f"{k} = {_val(v)}" for k, v in r.items() if k != "since" or v]
    return "\n".join(lines) + "\n"


def save(cfg: Config, path: str):
    """Write atomically, readable only by this user (it may hold an ASIAIR password)."""
    text = dumps(cfg)
    from_dict(tomllib.loads(text))           # never write something that won't load again
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def windows_package() -> str:
    """The package family name when running as the Microsoft Store (MSIX) app, else ""."""
    if os.name != "nt":
        return ""
    import ctypes
    n = ctypes.c_uint32(0)
    k = ctypes.windll.kernel32
    if k.GetCurrentPackageFamilyName(ctypes.byref(n), None) != 122:     # ERROR_INSUFFICIENT_BUFFER: packaged
        return ""
    buf = ctypes.create_unicode_buffer(n.value)
    return buf.value if k.GetCurrentPackageFamilyName(ctypes.byref(n), buf) == 0 else ""


def default_dir() -> str:
    """Where settings, state and logs live for this user."""
    if os.name == "nt":
        pkg = windows_package()
        if pkg and os.environ.get("LOCALAPPDATA"):
            # The Store app's own folder. Windows would quietly redirect %APPDATA% writes there anyway;
            # naming it means the page, the log and "Open Settings Folder" show where the files really are.
            return os.path.join(os.environ["LOCALAPPDATA"], "Packages", pkg, "LocalCache", "Roaming",
                                "Astro Session Downloader")
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "Astro Session Downloader")
    if os.uname().sysname == "Darwin":
        return os.path.expanduser("~/Library/Application Support/Astro Session Downloader")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "astro-session-downloader")
