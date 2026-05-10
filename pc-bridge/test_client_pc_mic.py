"""
Stand-in client that uses the laptop microphone instead of KORVO.

Hold SPACE to talk, release to send. Plays Claude's MP3 reply.
Lets you debug the bridge before the KORVO firmware is ready.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import threading

import numpy as np
import sounddevice as sd
import soundfile as sf
from websockets.asyncio.client import connect

URI = os.environ.get("BRIDGE_URI", "ws://127.0.0.1:8765")
SAMPLE_RATE = 16_000
BLOCK_MS = 20
BLOCK_SAMPLES = SAMPLE_RATE * BLOCK_MS // 1000
_dev = os.environ.get("MIC_DEVICE_INDEX", "").strip()
MIC_DEVICE_INDEX = int(_dev) if _dev else None


async def main() -> None:
    if MIC_DEVICE_INDEX is not None:
        info = sd.query_devices(MIC_DEVICE_INDEX, kind="input")
        print(f"[client] using mic device [{MIC_DEVICE_INDEX}] {info['name']!r}")
    else:
        print(f"[client] using DEFAULT mic device (set MIC_DEVICE_INDEX to override)")
    print(f"[client] connecting to {URI}")
    async with connect(URI, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "hello", "device_id": "pc-mic", "fw": "test"}))
        print("[client] connected. Press ENTER to start talking, ENTER again to stop. Ctrl+C to quit.")

        loop = asyncio.get_running_loop()
        mp3_buf = bytearray()

        async def reader() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    mp3_buf.extend(msg)
                    continue
                evt = json.loads(msg)
                kind = evt.get("type")
                if kind == "stt_final":
                    print(f"[you said] {evt['text']}")
                elif kind == "thinking":
                    print("[claude thinking...]")
                elif kind == "speaking_start":
                    mp3_buf.clear()
                elif kind == "speaking_end":
                    data, sr = sf.read(io.BytesIO(bytes(mp3_buf)))
                    print(f"[playing reply, {len(data)/sr:.1f}s]")
                    sd.play(data, sr)
                    sd.wait()
                elif kind == "error":
                    print(f"[error/{evt.get('stage')}] {evt.get('msg')}")

        reader_task = asyncio.create_task(reader())

        def wait_enter() -> None:
            sys.stdin.readline()

        try:
            while True:
                await loop.run_in_executor(None, wait_enter)
                print("[recording... press ENTER to stop]")
                await ws.send(json.dumps({"type": "ptt_start"}))
                stop_event = threading.Event()

                def cb(indata, frames, t, status) -> None:
                    pcm16 = (indata[:, 0] * 32767).astype(np.int16).tobytes()
                    asyncio.run_coroutine_threadsafe(ws.send(pcm16), loop)

                with sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="float32",
                    blocksize=BLOCK_SAMPLES,
                    callback=cb,
                    device=MIC_DEVICE_INDEX,
                ):
                    await loop.run_in_executor(None, wait_enter)
                    stop_event.set()

                await ws.send(json.dumps({"type": "ptt_end"}))
                print("[sent. waiting for reply...]")
        finally:
            reader_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
