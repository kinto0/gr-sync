# gr-sync

Wake a Ricoh GR III / GR IIIx over Bluetooth from a Raspberry Pi, pull new
photos over the camera's Wi-Fi, and (optionally) upload them to Google Photos
with rclone. No touching the camera, no manually toggling Wireless LAN
(which stock firmware resets to off at every power-on).

Verified Dec 2026 on a Pi Zero 2 W + GR IIIx: BLE wake from off, AP join,
photo pull, camera shutdown, home Wi-Fi rejoin — about 70 seconds for a
no-new-photos run, ~2 minutes with a photo to upload. Works from the same
or an adjacent room.

## How it works

`pull.py`:

1. **Failsafe first.** Arms a `systemd-run` timer that rejoins your home
   Wi-Fi after 600s no matter what — even if the script dies while the Pi
   is off your network. Disarmed only after a verified rejoin.
2. **Single BLE session.** Connects to the camera (advertises as `GR_XXXXXX`),
   reads and caches the camera AP SSID/password in `camera.json` (first run
   only), then writes, back to back:
   - WLAN Network Type = `1` (AP mode) — **before** the power-on write.
     This is the order the official app uses; writing a "power on" value
     to the Camera Power characteristic does not start the AP.
   - Operation Mode: if it reads `2` (bleStartup), write `1` (playback).
     Playback mode wakes the camera **without extending the lens**, so a
     lens cover stays on.
   Minimal round-trips matter on a weak through-wall BLE link. If the link
   drops after the writes land, the script proceeds to the AP join anyway.
3. **Join the camera AP.** NetworkManager's scan cache goes stale and hides
   the camera SSID (`No network with SSID ... found` while a phone sees it
   fine). A raw `sudo iwlist wlan0 scan` before each `sudo nmcli` connect
   refreshes NM's list. `sudo` is required — polkit denies networking
   control to non-session users over SSH.
4. **Pull over HTTP.** `GET http://192.168.0.1/v1/photos`, download files
   whose names aren't already in `incoming/`, `archive/`, or
   `uploaded.json`, then `POST /v1/device/finish` so the camera shuts down.
5. **Rejoin home Wi-Fi** (auto-detected active connection, or
   `GR_HOME_CONN`), delete the temporary camera connection, disarm failsafe.

`upload.py` (optional): watches `incoming/`, waits for files to stop
growing, uploads each with `rclone copy <file> <remote>:album/<album>`,
records it in `uploaded.json`, and moves it to `archive/` (kept, not
deleted). This also makes the folder a drop target for other sources —
e.g. a Samba share that the camera pushes to via custom-firmware sync.

`battery.py` (optional): reads the camera battery level over BLE and prints
a timestamped line. Handy from cron to measure standby drain.

## Hardware

- Raspberry Pi Zero 2 W (any Pi with BLE + Wi-Fi should work; the Zero 2 W
  shares one radio between BLE and Wi-Fi, which the sequence above handles).
- Ricoh GR III or GR IIIx. (GR IV uses a different BLE auth flow; untested.)
- Custom firmware is **not** required for the pull path — it uses the stock
  BLE GATT service and stock HTTP API. Custom firmware (e.g. GRLife) only
  adds the optional camera-push paths (SMB sync, AirDrop).

## Camera settings

Menu → E (Setup) → E6 Wireless Connection:

- Bluetooth Setting → Action Mode: **On anytime**
- Smartphone Link → Image Transfer while Off: **On**
- Smartphone Link → Auto Image Transfer: **On**

Notes:

- **USB cable plugged in disables wireless.** A charging shelf and BLE
  wake are mutually exclusive.
- Wireless LAN Setting resets to off at every power-on in stock firmware;
  that's exactly what the BLE wake works around — you never toggle it.

## Pairing (once)

The camera must be bonded to the Pi first; pairing requires entering the
6-digit passkey shown on the camera screen.

```sh
bluetoothctl
[bluetoothctl] agent KeyboardDisplay
[bluetoothctl] default-agent
[bluetoothctl] scan on        # find GR_XXXXXX, note its address
[bluetoothctl] pair AA:BB:CC:DD:EE:FF   # enter passkey from camera screen
[bluetoothctl] trust AA:BB:CC:DD:EE:FF
```

Then either let `pull.py` discover the `GR_*` advertiser on first run (it
caches address + AP credentials in `camera.json`), or copy
`config.example.json` to `camera.json` and fill it in. `camera.json`
contains your camera AP password — it's in `.gitignore`; keep it that way.

## Install

```sh
sudo apt install python3-pip wireless-tools network-manager
pip3 install bleak        # or: sudo apt install python3-bleak
# optional, for upload.py:
#   rclone (use a recent release; distro builds may be too old for
#   Google Photos) + `rclone config` with a "google photos" remote.
#   Tip: publish the OAuth consent screen — Testing mode expires
#   refresh tokens after 7 days.
# optional, for camera-push into incoming/: Samba share on incoming/.
```

Configuration is via environment variables; see `.env.example`. Defaults:
script directory for state, `incoming/` + `archive/` under it, rclone
remote `gphotos`, album `GR-Camera`, home connection auto-detected.

Run a pull:

```sh
python3 pull.py
```

Run the upload watcher under systemd with
`grsync-upload.service.example` (adjust paths/user, copy to
`/etc/systemd/system/`, `systemctl enable --now`).

Scheduling pulls is up to you — see battery note below before going nightly.

## Known limits

- **BLE range.** Same room is reliable; adjacent room works with the
  single-session sequence; farther is not. The Wi-Fi transfer itself is
  stable once the BLE handshake lands.
- **Filename dedupe.** Newness is by filename only. Format the card and
  the camera reuses `R0000001.JPG` — a new photo with an old name will be
  skipped. Clear `archive/`/`uploaded.json` (or rename) after formatting.
- **Battery.** "On anytime" BLE standby drains the DB-110 over weeks
  (measure yours with `battery.py`), and each wake + Wi-Fi pull costs a
  few percent. Nightly pulls of an unplugged camera will eventually flatten
  it; on-demand or arrival-triggered pulls are kinder.
- Photos are pulled, never deleted from the camera. The card remains your
  backup until uploads are verified.

## Credits

Protocol behavior pieced together from community research:

- jeph/gr-photo — GR WORLD BLE protocol research (WLAN-on before
  Operation Mode, playback wake).
- Grid (gridapp.eu) — GR Bluetooth/Wi-Fi write-up.
- fightZy/ricoh-gr-skill — BLE protocol notes.
- Nielk74/ricoh-gr3-android — GR III BLE investigation.

## License

TBD — see `LICENSE`.
