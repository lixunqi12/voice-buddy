"""Quick: list all input devices, mark the default."""
import sounddevice as sd

default = sd.default.device[0]
print("=== INPUT DEVICES ===")
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] <= 0:
        continue
    host = sd.query_hostapis(d["hostapi"])["name"]
    mark = "  *DEFAULT*" if i == default else ""
    print(f"  [{i:2d}] {d['name']!r:50s}  {d['max_input_channels']}ch  {host}{mark}")
