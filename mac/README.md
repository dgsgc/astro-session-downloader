# Astro Session Downloader for Mac

The downloader as an ordinary Mac app: download it, open it and set it up on its settings page. You don't need Terminal or Python. It runs the same downloader as every other way of installing it, with the same settings file and page.

It sits in the menu bar (a download arrow). The downloader runs in the background on its own: it starts when you log in, restarts if it stops and keeps its daily schedule when the menu is quit. It keeps the Mac awake only while a download is running.

Needs macOS 13 Ventura or later.

## Install

1. **Download** the zip for your Mac: Apple Silicon (M1 and later) or Intel. Not sure which? Apple menu → About This Mac.
2. **Unzip it and drag Astro Session Downloader into Applications**, then open it. It's signed and notarised by Apple, so it opens straight away.
3. **Set up:** the settings window opens by itself. With your ASIAIRs switched on, follow its three steps: find your ASIAIR, choose a folder, copy last night. (More in [Setting up](../README.md#setting-up).)

**Or with [Homebrew](https://brew.sh/):** `brew install --cask dgsgc/tap/astro-session-downloader` does steps 1 and 2 (it picks the right zip for your Mac), and `brew upgrade --cask astro-session-downloader` updates it. Then open it from Applications for step 3.

When macOS asks, allow it:
- **Background Items Added:** that's the downloader (System Settings → General → Login Items).
- **Find devices on your local network:** so it can reach your ASIAIRs.
- **Access files on a removable volume:** if your download folder is on an external drive.

## The menu

| | |
|---|---|
| Status | The last download and when, or what it's doing now |
| Open Settings and Status… | The settings and status in the app's own window (the same page also opens in any browser at http://localhost:8090). Opening the app again from Applications does the same. |
| Download Now | Starts a download straight away |
| Open Download Folder | Your download folder in Finder |
| More → Show Log, Open Settings Folder, Website and Help, Restart Downloader | |
| Daily Downloads | Off stops the downloader and keeps it stopped until you turn it on again |
| Show This Menu at Login | The menu itself; downloads happen either way |

## Uninstall

1. Stop and remove the background service:

   ```bash
   "/Applications/Astro Session Downloader.app/Contents/MacOS/Astro Session Downloader" --uninstall
   ```

2. Drag the app to the Bin.

   Installed with Homebrew? `brew uninstall --cask astro-session-downloader` does steps 1 and 2 (add `--zap` for step 3 too).
3. If you don't want your settings any more, delete `~/Library/Application Support/Astro Session Downloader`. Your downloaded frames are never touched.

## Build it yourself

```bash
mac/build.sh              # both apps, into mac/build/
mac/build.sh arm64        # Apple Silicon only
mac/build.sh x86_64       # Intel only (on Apple Silicon, pip runs through Rosetta)
```

You need Apple's command line tools (`xcode-select --install`). The first build downloads a standalone Python ([python-build-standalone](https://github.com/astral-sh/python-build-standalone), pinned by version and checksum in `build.sh`) and the packages in `requirements.txt`, and caches them in `~/Library/Caches/astro-session-downloader-build`. Set `SIGN_IDENTITY` to a code-signing certificate to sign it properly; otherwise it gets an ad-hoc signature.

The icon comes from the settings page's (`asd/web_static/icon.svg`): `swift mac/tools/make_icon.swift .` from the app folder remakes `mac/Resources/AppIcon.icns` and `windows/icon.ico`.

| File | What it does |
|---|---|
| `Sources/App/App.swift` | The menu |
| `Sources/App/Agent.swift` | Installs the background service (a LaunchAgent) |
| `Sources/Launcher/main.swift` | What the service runs: the bundled Python with `-m asd serve` |
| `Resources/Info.plist` | The app's name, version and the reasons shown in macOS's permission prompts |

If you ran it from source with `tools/install_service_mac.sh` before, the app takes over that background service; your settings stay where they are.
