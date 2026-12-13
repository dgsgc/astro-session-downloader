# Astro Session Downloader for Windows

The downloader as an ordinary Windows app: run the installer and set it up on its settings page. You don't need Python. It runs the same downloader as every other way of installing it, with the same settings file and page.

It sits in the notification area (by the clock) and runs the daily download itself, so it starts when you log in. Quitting it stops the daily downloads until you start it again (Start menu → Astro Session Downloader). It keeps the PC awake only while a download is running.

Needs 64-bit Windows 10 or 11.

## Install

1. **Download** `Astro-Session-Downloader-Setup.exe`. If your browser says it isn't commonly downloaded, choose **Keep** (in Edge: **… → Keep → Show more → Keep anyway**).
2. **Run it.** It installs for you only, so it doesn't need an administrator. Windows may say it “protected your PC” because the installer isn't signed yet: choose **More info → Run anyway**.
3. **Set up:** the settings window opens by itself. Add your ASIAIRs and your download folder, then **Save**.

If Windows Firewall asks, the downloader only needs **Private networks**.

## The tray menu

| | |
|---|---|
| Status | The last download and when, or what it's doing now |
| Open Settings and Status… | The settings and status in the app's own window (also a double-click on the icon). The same page opens in any browser at http://localhost:8090. |
| Download Now | Starts a download straight away |
| Open Download Folder | Your download folder in Explorer |
| More → Show Log, Open Settings Folder, Website and Help | |
| Start at Login | On by default |
| Quit (No Downloads Until It's Started Again) | Stops the downloader until you start it again |

## Uninstall

Settings → Apps → Astro Session Downloader → Uninstall. Your settings stay in `%APPDATA%\Astro Session Downloader` (delete it if you don't want them), and your downloaded frames are never touched.

## Build it yourself

On Windows, from the app folder:

```powershell
powershell -ExecutionPolicy Bypass -File windows\build.ps1             # the installer
powershell -ExecutionPolicy Bypass -File windows\build.ps1 -StageOnly  # just the app folder, no Inno Setup needed
```

It downloads a standalone Python ([python-build-standalone](https://github.com/astral-sh/python-build-standalone), pinned by checksum in `build.ps1`) and the packages, into `%LOCALAPPDATA%\astro-session-downloader-build`, then builds the installer with [Inno Setup 6](https://jrsoftware.org/isinfo.php) (installed with Chocolatey if it's missing). The result is `windows\build\Astro-Session-Downloader-Setup.exe`.

| File | What it does |
|---|---|
| `asdwin/tray.py` | The tray icon, running the downloader's schedule and settings page in the same process |
| `asdwin/window.py` | The settings window: the page in Microsoft Edge WebView2 (part of Windows 10 and 11), via pywebview |
| `build.ps1` | Builds the app folder and the installer |
| `installer.iss` | The installer: per user, start at login, stops the app before an update or uninstall |
| `icon.ico` | Made from the settings page's icon by `mac/tools/make_icon.swift` |
