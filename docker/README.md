# Astro Session Downloader on a NAS (Docker)

If your frames end up on a NAS anyway, run the downloader on the NAS itself. It copies the frames
straight from the ASIAIRs into a share there: no other computer has to be on in the morning, and no
extra box is needed.

## Will it run on my NAS?

**If your NAS can run Docker containers, it should run this.** It's proven with Docker on Linux, but nobody has told us they've run it on a NAS yet, so the list below goes by what each maker says it supports. If you try it, please [say how it went](https://github.com/dgsgc/astro-session-downloader/issues). Look in its app centre for Container
Manager, Container Station or Docker. The image is built for both Intel/AMD and 64-bit ARM
processors, which covers almost every NAS sold in the last several years.

| Should work | Won't |
|---|---|
| Synology “+” models (DS224+, DS423+, DS923+ and so on), with Container Manager | Synology value and “j” models (DS223j, DS124 and similar): Synology doesn't offer Container Manager on most of them |
| QNAP, Intel and ARM models, with Container Station | Older NAS boxes with 32-bit ARM processors |
| Asustor (Docker app), TerraMaster (TOS 5 or later) | TrueNAS CORE (no Docker; TrueNAS SCALE works) |
| Unraid, TrueNAS SCALE, OpenMediaVault | WD My Cloud Home and similar boxes without containers |
| Any Linux PC, mini PC or 64-bit Raspberry Pi with Docker | |

If yours isn't covered, run the downloader on a Mac, Windows PC or Raspberry Pi instead and choose a
folder on the NAS share as the download folder. If the image doesn't suit your NAS's processor,
Docker says so when it pulls it; nothing is half installed.

The image is `ghcr.io/dgsgc/astro-session-downloader` (for both Intel/AMD and ARM NAS boxes),
published with each release. To build it yourself instead, run `docker build -t
astro-session-downloader .` in the app's folder.

## Set up

1. **Make two folders** on the NAS:
   - one for the downloader's settings and logs, for example `/volume1/docker/astro-session-downloader`;
   - the share for the frames, for example `/volume1/astro/frames`.
2. **Start the container** with [compose.yaml](compose.yaml). Change three things in it:
   - `TZ`: your time zone (for example `Europe/London`, `America/New_York`). The 08:00 download and
     which night a frame belongs to follow it, so it matters.
   - `user`: the user and group ids that own the frames share, so the files are yours. Over SSH,
     `id yourname` shows them (on a Synology often `1026:100`). The settings folder must belong to
     that user too.
   - the two folders from step 1.
3. **Open the page** at `http://<your NAS>:8090` from any computer or phone at home, with your
   ASIAIRs switched on, and follow its three steps:
   - **Find your ASIAIR:** searching only works when the container uses the host's network (below).
     Otherwise choose **Type its address** and use its IP address: names ending in `.local` (like
     `2600air.local`) need the host's network too.
   - **Choose where your frames go:** pick `/frames` (the share, as the container sees it) or a
     folder inside it. It then refuses to download if the share isn't there, instead of filling the
     container.
   - **Copy last night:** it shows what it found, then copies it. Older nights stay on the ASIAIR
     until you ask for them.
4. **Alerts,** if you'd like them: phone (ntfy) or Discord, in the **Alerts** tab. “Alert on this
   computer” does nothing on a NAS.
5. **On your phone,** `http://<your NAS>:8090/view` is a small view-only status page. The main address
   opens the whole page, settings included, for anyone on your home network. To make it view only
   for everyone once it's set up, add `ASD_CHANGES_FROM_LAN: "0"` under `environment:` (with plain
   Docker, `-e ASD_CHANGES_FROM_LAN=0`); take it out again to change a setting.

With plain Docker instead of compose:

```bash
docker run -d --name astro-session-downloader --restart unless-stopped \
  -e TZ=Europe/London --user 1000:1000 \
  -v /volume1/docker/astro-session-downloader:/config \
  -v /volume1/astro/frames:/frames \
  -p 8090:8090 ghcr.io/dgsgc/astro-session-downloader:latest
```

## Good to know

- **Sleeping disks are fine.** Through the night it only reads the ASIAIRs' file lists, so it doesn't
  wake the NAS's disks. They spin up when frames are copied, which takes a few seconds more.
- **The NAS itself must stay on.** If it powers down or hibernates overnight, nothing runs: no early
  start and no morning download until it's back (then it catches up until 18:00).
- **Anyone on your home network can change its settings,** as with any NAS app. Don't forward port
  8090 through your router.
- **The page only answers to its own address.** These work as they are: the NAS's IP address, its plain
  name (`http://nas:8090`), and home names ending in `.local`, `.lan`, `.home`, `.home.arpa`,
  `.internal`, `.localdomain` or `.fritz.box`. Any other name gets a short message instead of the page,
  so a website can't reach it through your browser. If you open it under another name, through a
  reverse proxy, Tailscale or your own domain, add that name under `environment:` in compose.yaml and
  recreate the container (separate several with commas):

  ```yaml
  ASD_ALLOWED_HOSTS: "asd.example.com"
  ```

  With plain Docker, add `-e ASD_ALLOWED_HOSTS=asd.example.com`. The page has no password of its own,
  so keep a reverse proxy to your home network, or have it ask for one.
- **Starting early:** set your location under **When**, and it starts at dawn once the frames have
  gone quiet. If you also run [Astro Rig Monitor](https://github.com/dgsgc/astro-rig-monitor) with
  its relay on, it can start as soon as each plan ends, but it only finds the monitor when the
  container uses the host's network (below).
- **Host network:** to use `.local` names for the ASIAIRs, **Find devices** and Astro Rig Monitor's
  relay, replace `ports:` with `network_mode: host` in compose.yaml (or `--network host` instead of
  `-p`). The page is then on port 8090 of the NAS directly. If something else on the NAS already
  uses 8090, set `port` under `[web]` in `config.toml` in the settings folder (for example 8091)
  and restart the container.
- **Updating:** the page says when a new version is out. Pull the new image and recreate the container. Settings and history stay in the
  settings folder.
