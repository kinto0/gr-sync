#!/usr/bin/env python3
"""Read GR camera battery level over BLE. Address from GR_CAMERA_ADDRESS env
or camera.json ({"address": "AA:BB:CC:DD:EE:FF"}) next to this script."""
import asyncio, datetime, json, os
from pathlib import Path
from bleak import BleakClient, BleakScanner

BATTERY_C = "875fc41d-4980-434c-a653-fd4a4d4410c4"

def camera_address():
    addr = os.environ.get("GR_CAMERA_ADDRESS")
    if addr:
        return addr
    state = Path(__file__).resolve().parent / "camera.json"
    if state.exists():
        return json.loads(state.read_text()).get("address")
    return None

async def main():
    addr = camera_address()
    if not addr:
        print(datetime.datetime.now().isoformat(), "no camera address configured")
        return
    dev = await BleakScanner.find_device_by_address(addr, timeout=15)
    if not dev:
        print(datetime.datetime.now().isoformat(), "not-advertising")
        return
    c = BleakClient(dev, timeout=30)
    await c.connect()
    try:
        v = await c.read_gatt_char(BATTERY_C)
        print(datetime.datetime.now().isoformat(), list(v))
    finally:
        try:
            await c.disconnect()
        except Exception:
            pass

if __name__ == "__main__":
    asyncio.run(main())
