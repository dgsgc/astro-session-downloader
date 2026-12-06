# A pretend ASIAIR, for testing

A Docker container that looks enough like an ASIAIR to test the downloader with no rig switched
on: the `EMMC Images` share (guest, read-only, over SMB) with frames named and laid out the way an
ASIAIR saves them, and the guiding event stream on port 4400 that the early start listens to. You
drive it with `docker exec`: save frames, start guiding, end the plan.

The frames are random bytes with a FITS-like start, not images.

## Try the whole night in about 15 minutes

```bash
docker build -t fake-asiair tools/fake_asiair
docker build -t asd-test .
docker network create --subnet 10.77.0.0/24 asdtest
docker run -d --name fake-asiair --network asdtest --ip 10.77.0.20 fake-asiair
docker exec fake-asiair asiair frames 3       # three light frames of "ASD Test", saved now
docker exec fake-asiair asiair guide          # a plan is running
```

Run the downloader on the same network (settings in a volume, as on a NAS), with this
`config.toml` in it:

```toml
download_root = "/frames"
min_free_gb = 1

[schedule]
early = true

[wait]
quiet_minutes = 1

[notify]
desktop = false

[[rig]]
name = "Pretend AIR"
scope = "test"
host = "10.77.0.20"
share = "EMMC Images"
```

```bash
docker run -d --name asd-under-test --network asdtest --ip 10.77.0.10 -e TZ=Europe/London \
  -v asdtest-config:/config -v asdtest-frames:/frames asd-test
```

Its page is at `http://10.77.0.10:8090` from another container on that network. Then:

1. **Find ASIAIRs** finds `10.77.0.20`, and **Find shares** offers `EMMC Images`.
2. Within 5 minutes the **When** tab says the rig is waiting for its plan to end.
3. `docker exec fake-asiair asiair finish`: at its next look (up to 5 minutes) the downloader
   starts early, copies the frames and checks them.
4. `docker exec fake-asiair asiair frames 2`, then **Download now**: 2 new, 3 already there.

Between 08:00 and 18:00 there is no early start (the morning download handles the day), so run
this in the evening or night.

Other commands: `asiair flats N`, `asiair idle`, `asiair list`, `asiair --help`.

## Clean up

```bash
docker rm -f asd-under-test fake-asiair
docker volume rm asdtest-config asdtest-frames
docker network rm asdtest
```
