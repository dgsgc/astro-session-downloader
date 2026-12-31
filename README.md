# Astro Session Downloader

**Last night's frames, copied off your ASIAIRs and checked, before you've had breakfast.** Once imaging is over (or every morning at a set time) it copies the new light frames, and flats if you like, from each ASIAIR on your network to your own drive (a Seestar, StellarMate or Astroberry too: see [Other devices](#other-devices)), sorts them into a folder per target and night, checks every copy and tells you what arrived: on your computer, and on your phone if you like.

- **Set up in three steps:** it finds your ASIAIRs, you choose a folder, and it copies last night. Nothing is copied until you've seen what it will be.
- **Safe for your data:** it only ever reads from the ASIAIRs. Nothing on them is deleted, moved or changed, and nothing on your drive is ever overwritten.
- **Every copy checked:** each frame is checked by SHA-256 after copying, and read back from your drive before it's put in place. A Wi-Fi blip gets a retry, not a broken file.
- **Waits for the last frame:** it starts once frames have stopped changing, so a frame still being saved is never copied half-finished.
- **Tidy folders:** `M 31_redcat51/2026-11-12/`, with frames taken after midnight kept with the evening they belong to. Choose your own layout if you prefer, for example a folder per mosaic, panel, night and filter: `NGC 7000/NGC 7000_1-2/2026-11-12/OIII/`.
- **Starts when imaging ends:** at dawn once the frames stop, or the moment each plan ends if you also run [Astro Rig Monitor](https://astroimagingtools.com/astro-rig-monitor/) (see [Starting early](#every-morning)).
- **Nights off are normal:** rigs switched off give a calm “nothing to download”, not an error.
- **Phone alerts** through the free [ntfy](https://ntfy.sh) app, or Discord, with a reminder when an ASIAIR is running out of space.
- **Mac, Windows, a NAS (Docker), Linux and Raspberry Pi:** see [what's proven](#whats-proven).

**An optional extra: grading.** Tick **Also grade the frames** and each light frame copied is measured too (stars, HFR, star shape and sky), and ones that look spoilt, by cloud or wind for example, are flagged for you to check, with charts and previews. It's off until you ask for it. “Grade a folder…” (or `asd grade <folder>`) does the same for frames you already have. Nothing is deleted or moved: you decide.

Project page: https://astroimagingtools.com/astro-session-downloader/

**Status: released,** first in December 2026. The download logic has copied the frames off an ASIAIR mini and a ZWO ASI2600MC Air since November 2026, and a third ASIAIR since December, first as Mac scripts and now as this app, which starts as soon as the last plan ends by hearing it through Astro Rig Monitor's relay. Devices other than ASIAIRs are still in testing: see [What's proven](#whats-proven).

## What's proven

*Proven* means it has been run for real, against a real ASIAIR where that applies. *Testing* means it's built to work and passes its tests, but nobody has told us they've used it for real yet. If you do, please [say how it went](https://github.com/dgsgc/astro-session-downloader/issues).

| | Proven | Testing |
|---|---|---|
| **Devices** | Any ASIAIR | Seestar S50 and S30, StellarMate, Astroberry, other shared folders |
| **Runs on** | Mac with Apple Silicon, Windows 10, Docker on Linux, Raspberry Pi (installing and running) | Intel Mac, Windows 11, Docker on a NAS (Synology, QNAP, Unraid, TrueNAS and others) |
| **Copying** | Light frames, checked copies, starting when plans end | Flats and dark flats, starting at dawn |
| **Alerts** | On the computer | Phone (ntfy) and Discord |
| **Setup and status** | The three-step first setup, the settings page, setting up by hand, the status page on a phone | |

## Install

Downloads are on the [releases page](https://github.com/dgsgc/astro-session-downloader/releases/latest):

| System | Download | Guide |
|---|---|---|
| Mac (macOS 13 or later) | `Astro-Session-Downloader-Apple-Silicon.zip` or `…-Intel.zip`, or with [Homebrew](https://brew.sh/): `brew install --cask dgsgc/tap/astro-session-downloader` | [mac/README.md](mac/README.md) |
| Windows 10 or 11 (64-bit) | [Microsoft Store](https://apps.microsoft.com/detail/9P1SQ57SFX3H), or `Astro-Session-Downloader-Setup.exe` | [windows/README.md](windows/README.md) |
| NAS that runs Docker (Synology “+” models, QNAP, Unraid, TrueNAS SCALE and more) | `ghcr.io/dgsgc/astro-session-downloader` | [docker/README.md](docker/README.md) |
| Linux, Raspberry Pi | the source code (zip) | below |

The Mac and Windows apps have Python and everything else inside. The Mac app is signed and notarised by Apple. The Microsoft Store version installs without warnings and the Store keeps it up to date. The Windows installer from GitHub isn't signed yet, so Windows may warn you the first time: the Windows guide says how to run it anyway.

**Linux and Raspberry Pi** (Raspberry Pi OS Bookworm or newer, or any Linux with Python 3.11 or later and systemd): download the source code and run `tools/install_service_linux.sh` from its folder, as your normal user. It installs the Python packages in a private environment (`.venv`, so nothing system-wide; on Raspberry Pi OS, Debian and Ubuntu it first adds Python's `python3-venv` package if it's missing, which may ask for your password), starts the downloader now and at every boot, and asks whether you want to set it up from other computers on your network: say yes on a Pi without a screen, then open `http://<the Pi's name>.local:8090` from your phone or computer. `tools/install_service_linux.sh --remove` takes it off again.

**From source** on any system with Python 3.11 or later:

```bash
python3 -m pip install -r requirements.txt
python3 -m asd
```

It opens the settings page at http://localhost:8090. To start it at login: `tools/install_service_mac.sh` on a Mac, or `powershell -ExecutionPolicy Bypass -File tools\install_service_windows.ps1` on Windows.

Run it on a computer that's on, or wakes up, in the morning, on the same network as your ASIAIRs. Each ASIAIR must be on your home network (station mode), not only its own hotspot.

## Setting up

The first time you open it, there are three steps. Switch your ASIAIRs on first.

1. **Find your ASIAIR.** It searches your home network by itself. Untick any you don't want, and give each a name: it's used in the folder names. If nothing is found, check it's joined to your home Wi-Fi, or choose **Type its address** (it's in the ASIAIR app, or your router).
2. **Choose where your frames go.** If the folder is on an external drive, it notices, and copies nothing while that drive is unplugged.
3. **Copy last night.** It shows how many frames it found, of which target, and how big they are. Then one button copies them.

That's all: from then on it copies new frames every morning at 08:00. If the computer is off or asleep then, it catches up when it's back, until 18:00.

**Older nights.** The first copy takes only the latest night on each device. Older ones stay on the device, and the morning downloads leave them there too, until you choose **Copy the older nights too** at the end. To do that later, clear **Leave frames from nights before this date on the device** under **More** for each device in **Devices**, then **Save** and **Download now**.

### All the settings

**Set everything up by hand instead** skips the three steps. Everything is in the settings page's tabs, to change whenever you like:

1. **Where the frames go:** your download folder. If it's on an external drive, put the drive under **External drive** (the page suggests it), so nothing is downloaded while the drive is unplugged.
2. **Your devices:** click **Find devices** (with your ASIAIRs switched on) and click each one it finds, or **Add one by hand** with the address from the ASIAIR app or your router. For something other than an ASIAIR, pick it under **Device**. Give each a name and a short telescope name for the folders, and a fixed address in your router if you can. Click **Find shares** and pick the storage holding your images: usually **EMMC Images**.
   Tick **Also copy flats** if your plans take flats (ASIAIR autorun flats, for example).
3. **When:** 08:00 by default. If the computer is off or asleep then, it catches up when it's back, until 18:00. **Start as soon as imaging is over** is on by default (see below); add your latitude and longitude (**Use this computer's location** fills them in) so it can also go by dawn.
4. **Alerts:** on this computer, and optionally your phone (ntfy) or Discord. **Send a test alert** to check.
5. **Save**, then **Check (copy nothing)** to see where everything would go, or **Download now** to start one straight away.

## Other devices

The ASIAIR is what the downloader was built and proven on. It can also read from other imaging computers that share their storage over the network (SMB, as Windows file sharing does), and from a [Star Tracker Controller](https://astroimagingtools.com/star-tracker-controller/). Pick the type under **Device**; each knows where that device keeps its frames and how it names them.

| Device | Status | What it copies | Notes |
|---|---|---|---|
| **ASIAIR** | Proven | Frames in Autorun and Plan's `Light` folders | Guest share **EMMC Images**. Early start can tell when the plan has ended. |
| **Seestar** (S50, S30) | Testing | The single frames in `MyWorks/<target>_sub`, not the Seestar's stacked images | Turn on **Save each frame** in the Seestar app, and put the Seestar on your home Wi-Fi (station mode). Guest share **EMMC Images**. |
| **StellarMate, Astroberry** (KStars/Ekos) | Testing | Ekos's `<target>/Light/<filter>/` folders, and `Flat` with **Also copy flats** | Needs the device's file-sharing username and password. **Find shares** tries the usual names. |
| **Star Tracker Controller** (a DSLR on a star tracker) | Testing | The photos from its imaging runs (RAW), straight off the camera's card | No share or login, just its address. Leave the controller and the camera switched on, on your home Wi-Fi, until the copy is done: about 7 to 15 seconds a photo. It waits for a run to end, and deletes nothing. |
| **Other** | Testing | Every `.fit` and `.fits` frame, except darks, bias frames and stacked results | For any shared folder. The target is the folder a frame is in. |

*Testing* means the rules come from each maker's documentation and users' reports, and pretend devices pass the tests, but nobody has run it against the real device yet. Please check the first download, and tell us how it went.

Only ASIAIRs tell the downloader when their plan has ended, so with other devices an early start waits for dawn (set your location), and otherwise the morning download picks the frames up.

**If frames are missed or land in the wrong folder:** under the device's **More**, **Make a folder listing** saves a text file (to your Downloads folder) of every file name on the device, with what the downloader makes of each one. It holds no pictures. Send it with your report in [GitHub Issues](https://github.com/dgsgc/astro-session-downloader/issues), and the rules can be fixed for everyone. **Only this folder in the share** limits a device to one folder, for example `MyWorks` on a Seestar.

## Every morning

| Alert | Meaning |
| --- | --- |
| **Frames downloaded** | New frames copied and checked, with a count per rig and target. |
| **No new frames** | The rigs were on but there was nothing new. |
| **Nothing to download** | No ASIAIR answered. Normal after a night off. |
| **Needs a look** | A frame wouldn't copy, a file name clashed or a rig was still saving frames after an hour. The page's log says which. |
| **Download failed** | It couldn't start: the drive isn't connected, isn't writable or is too full. It tries again every hour until the catch-up time. |

**Starting early.** Through the night the app looks at each rig's frames every few minutes. Once every rig that imaged has stopped saving frames for the quiet time (10 minutes) and dawn has come, the download starts there and then. It needs your location for dawn (**When** → **Use this computer's location**); without it, the download waits for the morning time.

If you run [Astro Rig Monitor](https://github.com/dgsgc/astro-rig-monitor) 0.3.25 or later with its relay on (on the monitor's setup page, for each rig: **More → Let other tools reach this ASIAIR through this computer**; see [its guide](https://github.com/dgsgc/astro-rig-monitor/blob/main/docs/configuration.md#other-tools-through-the-monitor-optional-relay_port)), the app also hears each ASIAIR's plan end (the ASIAIR stops its guide camera after guiding) and can start in the small hours. It never connects to an ASIAIR's guiding port itself: an ASIAIR lets only two devices in, and those places belong to the ASIAIR app and the monitor. It finds the monitor by itself on your home network. A rig that's switched off, or hasn't saved anything tonight, doesn't hold the others up, and on a night off nothing happens early. The morning download still runs at the set time to pick up anything later, and after a good early start it only alerts you if it copied something.

**Deleting frames from the ASIAIR is up to you,** once you're happy they're safely copied. Each alert says how much space is left on each device, and once one has less than 10 GB free it reminds you to clear it (change the level, or turn it off, under **Alerts**). Frames left on the ASIAIR are skipped next time, unless you've moved them out of the download folder, in which case they're copied again.

## Questions

**Something not working?** Open an issue on [GitHub Issues](https://github.com/dgsgc/astro-session-downloader/issues) with what you expected and what happened. The settings page's **Show log** (on the Status tab) has the details: paste the part around the problem, leaving out any ntfy or Discord addresses.

**Which frames does it copy?** Light frames: `.fit` and `.fits` files in a folder called `Light`, as the ASIAIR saves them in Autorun and Plan. With **Also copy flats** on, flats and dark flats too: each goes into a `Flats` (or `Dark Flats`) folder inside the session of every target that rig shot that night, with a filter folder inside it if your layout has no `{filter}`. Flats from a night with no light frames go under `Flats`. Darks, bias frames and JPEG previews are left alone.

**How does it name the target folder?** From the folder the ASIAIR saved the frame in, or else from the file name (`Light_M 31_120.0s_...`). Characters some drives can't store, such as `:`, become `_`.

**What if a file of the same name is already there?** Same size: skipped as already copied. Different size: both are left untouched and the alert says “needs a look”.

**Does it upset imaging?** It only reads files, and waits until the ASIAIR has stopped saving frames. Through the night it lists each rig's frames every 5 minutes (a few seconds' work) and, with Astro Rig Monitor's relay, listens to its guiding events. It never sends the ASIAIR anything and never takes one of the two places an ASIAIR keeps for the ASIAIR app. Untick **Start as soon as imaging is over** if you'd rather nothing touched the ASIAIRs until morning.

**How does Find devices work?** ASIAIRs don't announce themselves, so it tries every address on your home network for file sharing, then for an ASIAIR's guiding port (4400) or a Seestar's (4700), and asks your router for each one's name (which is how it knows a StellarMate or Astroberry). It only opens and closes connections: nothing is sent. It takes a few seconds, and finds only devices that are on and joined to your home Wi-Fi. Check the device type of each one it adds.

**Does it work with Astro Rig Monitor?** Yes. They're separate apps, and each works without the other. If [Astro Rig Monitor](https://astroimagingtools.com/astro-rig-monitor/) is running on your home network, **Find devices** and the first setup also offer the ASIAIRs it knows, with the names you gave them there; you choose which to keep. The Status tab links to its page. Neither app changes the other's settings. (With an older monitor this needs its relay turned on.)

**How do I hear about new versions?** Once a day the app asks GitHub for the latest version number (nothing about you is sent). When there's a newer one, the page and the menu say so, with a link to download it; install it over the old one and your settings are kept. Turn it off under **Alerts**.

**Can I open the page from my phone?** Yes, a view-only status page. In **Alerts**, turn on **Let other devices on this network see the status page**, then **Save settings**: it shows the address to open on your phone, which must be on the same Wi-Fi. It's off unless you turn it on. If Windows asks about its firewall, allow private networks.

Anyone on that Wi-Fi can open the page, and it has no password. It shows your devices' names, the targets, how many frames were copied, and the space left. It can't start or stop a download or change a setting, and it never shows your frames, folders, passwords, alert links, location or your devices' addresses. Turn it off on a laptop you take to other networks.

To let other computers use the whole page, settings included, also set `changes_from_lan = true` under `[web]` in the settings file. Only do that on a network you trust. (Docker works this way already, because a NAS has no screen of its own; so does the Linux installer if you say yes to its question.) The page then answers to this computer's IP address and home network names only; for another name, such as a reverse proxy's, set `ASD_ALLOWED_HOSTS` as in the [Docker guide](docker/README.md#good-to-know).

**Mac: “macOS blocked access” with an external drive.** When run from source in the background, macOS can silently refuse Python access to external drives. Add your Python to System Settings → Privacy & Security → Full Disk Access. The Mac app asks for access properly instead.

## How it works

1. **Connect.** Each ASIAIR shares its storage over SMB (Windows file sharing), and so do the other devices. The app talks to it directly with the [smbprotocol](https://github.com/jborean93/smbprotocol) package, as a guest (or with the device's login), opening files for reading only. Nothing is mounted, so it works the same on every system and needs no admin rights. An ASIAIR that doesn't answer counts as switched off.
2. **Wait for the last frame.** It lists the frames and their sizes, and waits until that list hasn't changed for 10 minutes (only a minute after an early start, which has already seen them go quiet).
3. **Plan.** It works out each frame's target and night, skips frames already on your drive, and checks there's enough free space, leaving at least 20 GB.
4. **Copy and check.** Each frame is read once: the data goes to a temporary file while a SHA-256 checksum is worked out from the same bytes. The temporary file is then read back from your drive and checksummed again. Only if both match and the size is right is it renamed into place, never replacing an existing file. The file's date is kept.
5. **Report.** One alert sums up the run; the page shows the history and each run's log.

## Development

```bash
python3 -m unittest discover -s tests
```

The tests build fake ASIAIR folders (and, on a Mac, a temporary exFAT disk) and run the whole download against them, plus the schedule, the settings file and the settings page. They never touch a real drive or ASIAIR.

| File | What it does |
|---|---|
| `asd/engine.py` | One download run: connect, wait, plan, copy, report |
| `asd/copier.py` | Copying one frame with checksums, never overwriting |
| `asd/frames.py` | Which files are light frames on an ASIAIR; target, night and folder names |
| `asd/devices.py` | The other devices: which files are frames, and their target and filter |
| `asd/discover.py` | Find devices |
| `asd/sources.py` | Reading an ASIAIR's share (smbprotocol), or a folder |
| `asd/service.py` | The daily schedule and catch-up |
| `asd/early.py`, `asd/sun.py` | Starting early: when every rig has finished, and dawn |
| `asd/planwatch.py`, `asd/relay.py` | Hearing each ASIAIR's plan end through Astro Rig Monitor's relay |
| `asd/suite.py` | Working alongside Astro Rig Monitor: `/api/suite`, and offering its ASIAIRs |
| `asd/mdns.py` | Looking up `.local` names where the system can't (in Docker, for example) |
| `asd/updates.py` | The once-a-day new-version check |
| `asd/web.py`, `asd/web_static/` | The settings page |
| `asd/notify.py` | Desktop, ntfy and Discord alerts |
| `asd/config.py` | The settings file |
| `mac/` | The Mac app: menu-bar app, background launcher, build script |
| `windows/` | The Windows app: tray icon (`asdwin`), build script, installer |

## Licence

MIT: see [LICENSE](LICENSE). Use it, change it, share it. The apps bundle Python and a few open-source packages under their own licences: see [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) (`tools/make_notices.py` remakes it).
