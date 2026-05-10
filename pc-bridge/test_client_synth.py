"""
Mic-less end-to-end test.

Synthesizes a Chinese question via edge-tts -> resamples to 16kHz PCM ->
streams it to the bridge as if a user spoke -> plays back the AI reply.

Use when your laptop mic is dead and you want to verify the pipeline.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys

import edge_tts
import numpy as np
import sounddevice as sd
import soundfile as sf
from websockets.asyncio.client import connect

URI = os.environ.get("BRIDGE_URI", "ws://127.0.0.1:8765")
QUESTION = sys.argv[1] if len(sys.argv) > 1 else "屏幕上现在是什么内容？用一句话告诉我。"
TTS_VOICE = "zh-CN-YunxiNeural"  # different voice from server reply (easier to tell apart)
SAMPLE_RATE = 16_000
CHUNK_MS = 20
CHUNK_SAMPLES = SAMPLE_RATE * CHUNK_MS // 1000


async def synth_to_pcm16(text: str) -> bytes:
    """Synthesize `text` -> 16 kHz mono int16 PCM bytes."""
    print(f"[synth] generating: {text!r}")
    mp3 = bytearray()
    async for chunk in edge_tts.Communicate(text, TTS_VOICE).stream():
        if chunk["type"] == "audio":
            mp3.extend(chunk["data"])
    audio, sr = sf.read(io.BytesIO(bytes(mp3)), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != SAMPLE_RATE:
        # Cheap linear-interp resample (good enough for Whisper).
        n_out = int(len(audio) * SAMPLE_RATE / sr)
        x_old = np.linspace(0, 1, len(audio))
        x_new = np.linspace(0, 1, n_out)
        audio = np.interp(x_new, x_old, audio)
    pcm16 = (audio * 32767).astype(np.int16).tobytes()
    print(f"[synth] {len(pcm16)//2} samples = {len(pcm16)/2/SAMPLE_RATE:.2f}s of audio")
    return pcm16


async def main() -> None:
    pcm = await synth_to_pcm16(QUESTION)
    print(f"[client] connecting to {URI}")
    async with connect(URI, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "hello", "device_id": "synth", "fw": "test"}))
        await ws.recv()  # ack
        print("[client] connected, sending audio ...")

        mp3_buf = bytearray()
        done = asyncio.Event()

        async def reader() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    mp3_buf.extend(msg)
                    continue
                evt = json.loads(msg)
                kind = evt.get("type")
                if kind == "stt_final":
                    print(f"[bridge] you said: {evt['text']!r}")
                elif kind == "thinking":
                    print("[bridge] thinking ...")
                elif kind == "speaking_end":
                    print(f"[bridge] reply mp3 received: {len(mp3_buf)} bytes")
                    data, sr = sf.read(io.BytesIO(bytes(mp3_buf)))
                    print(f"[client] playing reply, {len(data)/sr:.1f}s ...")
                    sd.play(data, sr)
                    sd.wait()
                    done.set()
                elif kind == "error":
                    print(f"[bridge] ERROR ({evt.get('stage')}): {evt.get('msg')}")
                    done.set()

        reader_task = asyncio.create_task(reader())
        await ws.send(json.dumps({"type": "ptt_start"}))
        chunk_bytes = CHUNK_SAMPLES * 2
        for i in range(0, len(pcm), chunk_bytes):
            await ws.send(pcm[i:i + chunk_bytes])
            await asyncio.sleep(CHUNK_MS / 1000)  # pace at real-time
        await ws.send(json.dumps({"type": "ptt_end"}))
        print("[client] sent. waiting for reply ...")
        try:
            await asyncio.wait_for(done.wait(), timeout=120)
        finally:
            reader_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
