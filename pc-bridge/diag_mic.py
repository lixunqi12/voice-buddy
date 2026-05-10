"""List input devices, test each one for 2s, print peak amplitude."""
import sys
import time
import numpy as np
import sounddevice as sd

print("=== ALL INPUT DEVICES ===\n")
default_input = sd.default.device[0]
for idx, dev in enumerate(sd.query_devices()):
    if dev["max_input_channels"] > 0:
        marker = " <-- default" if idx == default_input else ""
        host = sd.query_hostapis(dev["hostapi"])["name"]
        print(f"  [{idx:2d}] {dev['name']!r:50s}  {dev['max_input_channels']}ch  {host}{marker}")

print("\n=== RECORDING 2s FROM EACH DEVICE (speak now if you want it picked up) ===\n")

results = []
for idx, dev in enumerate(sd.query_devices()):
    if dev["max_input_channels"] <= 0:
        continue
    name = dev["name"][:40]
    sr = int(dev["default_samplerate"])
    try:
        rec = sd.rec(
            int(2 * sr),
            samplerate=sr,
            channels=1,
            device=idx,
            dtype="float32",
            blocking=True,
        )
        peak = float(np.max(np.abs(rec)))
        rms = float(np.sqrt(np.mean(rec ** 2)))
        results.append((idx, name, peak, rms))
        flag = "  <-- HAS SIGNAL" if peak > 0.05 else ""
        print(f"  [{idx:2d}] {name:42s}  peak={peak:.4f}  rms={rms:.5f}{flag}")
    except Exception as e:
        print(f"  [{idx:2d}] {name:42s}  ERROR: {e}")

print("\n=== SUMMARY ===")
hot = [r for r in results if r[2] > 0.05]
if not hot:
    print("No device picked up ANY signal. Check Windows: Settings > System > Sound > Input.")
    print("  - Make sure your mic is not muted (mic icon in tray)")
    print("  - Verify privacy: Settings > Privacy > Microphone > app access ON")
else:
    print(f"Devices with signal: {[r[0] for r in hot]}")
    print(f"Recommend setting MIC_DEVICE_INDEX={hot[0][0]} in test_client_pc_mic.py")
