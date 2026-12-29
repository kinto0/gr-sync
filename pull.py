#!/usr/bin/env python3
"""BLE-wake GR IIIx, join camera AP, pull new photos to incoming/, rejoin home Wi-Fi.
Failsafe: systemd-run timer rejoins home network after DEADLINE_SEC no matter what."""
import asyncio, json, os, subprocess, sys, time, urllib.request
from pathlib import Path

BASE = Path(os.environ.get('GR_SYNC_HOME', Path(__file__).resolve().parent))
INCOMING = Path(os.environ.get('GR_INCOMING', BASE/'incoming'))
ARCHIVE = Path(os.environ.get('GR_ARCHIVE', BASE/'archive'))
LOG = BASE/'pull.log'; STATE = BASE/'camera.json'  # {"address": "AA:BB:.."} after pairing
HOME_CONN = os.environ.get('GR_HOME_CONN')  # default: auto-detect active wifi
DEADLINE_SEC = 600
POWER = 'b58ce84c-0666-4de9-bec8-2d27b27b3211'
SSID_C = '90638e5a-e77d-409d-b550-78f7e1ca5ab4'
PASS_C = '0f38279c-fe9e-461b-8596-81287e8c9a81'
NTYPE_C = '9111cdd0-9f01-45c4-a2d4-e09e8fb0424d'
OPMODE_C = '1452335a-ec7f-4877-b8ab-0f72e18bb295'  # 0 capture 1 playback 2 bleStartup

def log(m):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {m}"
    print(line, flush=True)
    with open(LOG, 'a') as f: f.write(line + '\n')

def sh(*args, timeout=60):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)

def active_wifi():
    r = sh('nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active')
    for ln in r.stdout.splitlines():
        name, _, typ = ln.rpartition(':')
        if typ == '802-11-wireless':
            return name.replace('\\:', ':')
    return None

def arm_failsafe(home):
    # Independent timer: even if this process dies/hangs, home network returns.
    sh('sudo', 'systemd-run', f'--on-active={DEADLINE_SEC}s', '--unit=grsync-failsafe',
       '/usr/bin/nmcli', 'connection', 'up', home)
    log(f'failsafe armed: rejoin {home!r} in {DEADLINE_SEC}s')

def disarm_failsafe():
    sh('sudo', 'systemctl', 'stop', 'grsync-failsafe.timer')
    sh('sudo', 'systemctl', 'reset-failed', 'grsync-failsafe.timer', 'grsync-failsafe.service')

def rejoin(home):
    r = sh('sudo','nmcli', 'connection', 'up', home, timeout=90)
    log(f'rejoin home: rc={r.returncode}')
    for _ in range(30):
        if sh('ip', '-4', 'addr', 'show', 'wlan0').stdout.count('inet '):
            return True
        time.sleep(2)
    return False

async def ble_wake_and_ap():
    from bleak import BleakClient, BleakScanner
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    addr = state.get('address')
    ssid, pw = state.get('ssid'), state.get('password')
    if not addr:
        dev = await BleakScanner.find_device_by_filter(
            lambda d, ad: (d.name or '').startswith('GR_'), timeout=20)
        if not dev: raise RuntimeError('camera not advertising GR_*')
        addr = dev.address
    # Single BLE session, minimal round-trips (weak through-wall link):
    # cached SSID/pass skip reads; no before-state reads; WLAN-on then
    # opmode check/write back-to-back. EOF after writes -> proceed to
    # AP join anyway, camera may already be waking.
    writes_done = False
    last_err = None
    for attempt in range(5):
        dev = await BleakScanner.find_device_by_address(addr, timeout=15)
        if not dev:
            log(f'BLE attempt {attempt}: not advertising')
            await asyncio.sleep(2); continue
        log(f'BLE connect attempt {attempt} {addr}')
        c = BleakClient(dev, timeout=30)
        try:
            await c.connect()
            if not c.is_connected: raise RuntimeError('not connected')
            events = {}
            def mk(name):
                def cb(ch, d):
                    events[name] = list(d); log(f'notify {name}={list(d)}')
                return cb
            for uuid, name in [(NTYPE_C,'ntype'),(OPMODE_C,'opmode')]:
                try: await c.start_notify(uuid, mk(name))
                except Exception as e: log(f'subscribe {name} failed: {e!r}')
            if not ssid or not pw:
                ssid = (await c.read_gatt_char(SSID_C)).decode().strip('\x00')
                pw = (await c.read_gatt_char(PASS_C)).decode().strip('\x00')
                state.update(address=addr, ssid=ssid, password=pw)
                STATE.write_text(json.dumps(state))
                log(f'camera AP ssid={ssid!r} (cached)')
            await c.write_gatt_char(NTYPE_C, bytes([1]), response=True)
            log('WLAN-on write ok')
            op = list(await c.read_gatt_char(OPMODE_C))
            log(f'opmode={op}')
            if op == [2]:
                await c.write_gatt_char(OPMODE_C, bytes([1]), response=True)
                log('opmode bleStartup -> playback write ok (power-on)')
            writes_done = True
            # wait for AP-on notify, max 10s, same session
            for _ in range(20):
                if events.get('ntype') == [1] and events.get('opmode') in ([1], None):
                    break
                await asyncio.sleep(0.5)
            log(f'notify state: {events}')
            break
        except Exception as e:
            last_err = e
            log(f'BLE attempt {attempt} failed: {e!r} writes_done={writes_done}')
            if writes_done and ssid and pw:
                log('proceeding to AP join despite BLE drop')
                break
            await asyncio.sleep(2)
        finally:
            try: await c.disconnect()
            except Exception as e: log(f'BLE disconnect error (ignored): {e!r}')
    else:
        raise RuntimeError(f'BLE wake failed after 5 attempts: {last_err!r}')
    if not ssid or not pw:
        raise RuntimeError('no camera AP credentials')
    log('BLE session done (frees radio for Wi-Fi)')
    return ssid, pw

def join_camera_ap(ssid, pw):
    sh('sudo','nmcli', 'connection', 'delete', 'gr-camera')
    for attempt in range(18):
        # NM scan cache goes stale and hides the camera AP (join fails
        # 'No network with SSID found' while iwlist/phone see it).
        # A raw iwlist scan refreshes NM's list.
        sh('sudo', 'iwlist', 'wlan0', 'scan', timeout=30)
        time.sleep(2)
        sh('nmcli', 'device', 'wifi', 'rescan', timeout=30)
        r = sh('sudo','nmcli', 'device', 'wifi', 'connect', ssid, 'password', pw,
               'name', 'gr-camera', 'ifname', 'wlan0', timeout=90)
        log(f'join camera AP attempt {attempt} rc={r.returncode} {r.stderr.strip()[:160]}')
        if r.returncode == 0: return True
        time.sleep(5)
    return False

def http(path, method='GET', timeout=30):
    req = urllib.request.Request(f'http://192.168.0.1{path}', method=method)
    return urllib.request.urlopen(req, timeout=timeout)

def known_files():
    known = set()
    up = BASE/'uploaded.json'
    if up.exists():
        try: known |= {Path(k).name for k in json.loads(up.read_text())}
        except Exception: pass
    for root in (INCOMING, ARCHIVE):
        if root.exists():
            known |= {p.name for p in root.rglob('*') if p.is_file()}
    return known

def pull_photos():
    for _ in range(15):  # wait for HTTP API
        try:
            data = json.loads(http('/v1/photos', timeout=10).read()); break
        except Exception:
            time.sleep(2)
    else:
        raise RuntimeError('camera HTTP API never came up')
    known = known_files(); got = 0
    for d in data.get('dirs', []):
        for fn in d.get('files', []):
            if fn in known: continue
            dest = INCOMING/d['name']/fn
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + '.part')
            with http(f"/v1/photos/{d['name']}/{fn}", timeout=120) as r, open(tmp, 'wb') as f:
                while chunk := r.read(1 << 16): f.write(chunk)
            tmp.rename(dest); got += 1
            log(f'pulled {d["name"]}/{fn} ({dest.stat().st_size} bytes)')
    log(f'pull done: {got} new')
    return got

def main():
    INCOMING.mkdir(parents=True, exist_ok=True); ARCHIVE.mkdir(parents=True, exist_ok=True)
    home = HOME_CONN or active_wifi()
    if not home: log('no active wifi connection; abort'); return 1
    arm_failsafe(home)
    try:
        ssid, pw = asyncio.run(ble_wake_and_ap())
        time.sleep(5)  # AP spin-up
        if not join_camera_ap(ssid, pw): raise RuntimeError('could not join camera AP')
        pull_photos()
        try: http('/v1/device/finish', method='POST', timeout=10)
        except Exception: pass  # camera may drop link as it shuts down
    except Exception as e:
        import traceback; log('ERROR: '+repr(e)); log(traceback.format_exc())
        return 1
    finally:
        ok = rejoin(home)
        sh('sudo','nmcli', 'connection', 'delete', 'gr-camera')
        if ok: disarm_failsafe()
        log(f'home network back: {ok}')
    return 0

if __name__ == '__main__':
    sys.exit(main())
