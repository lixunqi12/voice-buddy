"""
voice_buddy — global hotkey + system tray client for the bridge.

Hold the configured hotkey (default: Ctrl+Alt+Space) to talk. Release to send.
Tray icon color shows state. Right-click for menu (reconnect / quit).

Run: python voice_buddy.py    (rename to .pyw to hide the console)
"""
from __future__ import annotations

import asyncio
import atexit
import ctypes
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from enum import Enum
from typing import Optional
from urllib.parse import urlparse

import keyboard
import numpy as np
import pystray
import sounddevice as sd
import soundfile as sf
from PIL import Image, ImageDraw
from websockets.asyncio.client import connect

# -------- config --------
URI = os.environ.get("BRIDGE_URI", "ws://127.0.0.1:8765")
HOTKEY = os.environ.get("HOTKEY", "pause").lower()
AUTOSTART_SERVER = os.environ.get("AUTOSTART_SERVER", "1") == "1"
SAMPLE_RATE = 16_000
BLOCK_MS = 20
BLOCK_SAMPLES = SAMPLE_RATE * BLOCK_MS // 1000
_dev = os.environ.get("MIC_DEVICE_INDEX", "").strip()
DEVICE_INDEX: Optional[int] = int(_dev) if _dev else None

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_SCRIPT = os.path.join(HERE, "server.py")
SERVER_LOG = os.path.join(HERE, "server.log")


def _bridge_addr() -> tuple[str, int]:
    p = urlparse(URI)
    return p.hostname or "127.0.0.1", p.port or 8765


def is_bridge_up() -> bool:
    host, port = _bridge_addr()
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def spawn_server() -> Optional[subprocess.Popen]:
    """Launch server.py silently in the background, logging to server.log.
    Returns the Popen handle (so we can kill it on Quit) or None on error."""
    if not os.path.exists(SERVER_SCRIPT):
        print(f"[spawn] server script not found: {SERVER_SCRIPT}")
        return None
    print(f"[spawn] launching server -> {SERVER_LOG}")
    log = open(SERVER_LOG, "ab", buffering=0)
    flags = 0
    if os.name == "nt":
        # CREATE_NO_WINDOW + new process group so we can kill the whole tree
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-u", SERVER_SCRIPT],
            cwd=HERE,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        print(f"[spawn] server pid={proc.pid}")
        return proc
    except Exception as e:
        print(f"[spawn] failed: {e!r}")
        return None


class State(Enum):
    DISCONNECTED = "disconnected"
    IDLE = "idle"
    RECORDING = "recording"
    THINKING = "thinking"
    SPEAKING = "speaking"


COLORS = {
    State.DISCONNECTED: "#888888",
    State.IDLE:         "#3399FF",
    State.RECORDING:    "#FF3333",
    State.THINKING:     "#FFAA00",
    State.SPEAKING:     "#33CC33",
}


def make_icon(color: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=color, outline="#222222", width=2)
    return img


def play_file_blocking(path: str) -> None:
    """Play any audio file (m4a/mp3/wav/etc.) by decoding via bundled ffmpeg
    to in-memory WAV and pushing to sounddevice. Blocks until playback ends."""
    if not path or not os.path.exists(path):
        print(f"[play_file] not found: {path}")
        return
    try:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:
        print(f"[play_file] imageio-ffmpeg unavailable: {e!r}")
        return
    proc = subprocess.run(
        [ff, "-i", path, "-f", "wav", "-acodec", "pcm_s16le",
         "-ar", "44100", "-ac", "2", "pipe:1"],
        capture_output=True,
    )
    if proc.returncode != 0:
        print(f"[play_file] ffmpeg failed: {proc.stderr[-300:]!r}")
        return
    try:
        data, sr = sf.read(io.BytesIO(proc.stdout))
    except Exception as e:
        print(f"[play_file] sf.read failed: {e!r}")
        return
    sd.play(data, sr)
    sd.wait()


class App:
    def __init__(self) -> None:
        self.state: State = State.DISCONNECTED
        self.last_status: str = ""
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.ws = None
        self.input_stream: Optional[sd.InputStream] = None
        self.icon: Optional[pystray.Icon] = None
        self.mp3_buf = bytearray()
        self.server_proc: Optional[subprocess.Popen] = None

    # -------- state / icon --------
    def set_state(self, state: State, status: str = "") -> None:
        self.state = state
        if status:
            self.last_status = status
        if self.icon:
            self.icon.icon = make_icon(COLORS[state])
            self.icon.title = self._title()
        print(f"[state] {state.value}{(' — ' + status) if status else ''}")

    def _title(self) -> str:
        s = f"voice-buddy [{self.state.value}]"
        if self.last_status:
            s += f"\n{self.last_status}"
        s += f"\nhotkey: hold {HOTKEY}"
        return s

    # -------- WebSocket session --------
    async def run_async(self) -> None:
        self.loop = asyncio.get_running_loop()
        while True:
            try:
                async with connect(URI, max_size=8 * 1024 * 1024) as ws:
                    self.ws = ws
                    await ws.send(json.dumps({"type": "hello", "device_id": "voice-buddy"}))
                    self.set_state(State.IDLE, f"connected to {URI}")
                    await self._handle_session(ws)
            except Exception as e:
                self.ws = None
                self.set_state(State.DISCONNECTED, f"error: {e!r}")
                await asyncio.sleep(2)

    async def _handle_session(self, ws) -> None:
        async for msg in ws:
            if isinstance(msg, bytes):
                if self.state == State.SPEAKING:
                    self.mp3_buf.extend(msg)
                continue
            try:
                evt = json.loads(msg)
            except json.JSONDecodeError:
                continue
            kind = evt.get("type")
            if kind == "ack":
                pass
            elif kind == "stt_final":
                self.set_state(self.state, f"you: {evt['text']}")
            elif kind == "thinking":
                self.set_state(State.THINKING)
            elif kind == "speaking_start":
                self.set_state(State.SPEAKING)
                self.mp3_buf.clear()
            elif kind == "speaking_end":
                try:
                    data, sr = sf.read(io.BytesIO(bytes(self.mp3_buf)))
                    await asyncio.to_thread(sd.play, data, sr)
                    await asyncio.to_thread(sd.wait)
                except Exception as e:
                    print(f"[playback] error: {e!r}")
                self.set_state(State.IDLE)
            elif kind == "play_file":
                path = evt.get("path", "")
                self.set_state(State.SPEAKING, f"playing: {os.path.basename(path)}")
                try:
                    await asyncio.to_thread(play_file_blocking, path)
                except Exception as e:
                    print(f"[play_file] error: {e!r}")
                self.set_state(State.IDLE)
            elif kind == "error":
                self.set_state(State.IDLE, f"error/{evt.get('stage')}: {evt.get('msg')}")

    # -------- recording (called from hotkey thread) --------
    def start_recording(self) -> None:
        if self.state != State.IDLE or not self.ws or not self.loop:
            return
        self.set_state(State.RECORDING)
        asyncio.run_coroutine_threadsafe(
            self.ws.send(json.dumps({"type": "ptt_start"})), self.loop,
        )

        def cb(indata, frames, t, status) -> None:
            pcm = (indata[:, 0] * 32767).astype(np.int16).tobytes()
            try:
                asyncio.run_coroutine_threadsafe(self.ws.send(pcm), self.loop)
            except Exception:
                pass

        try:
            self.input_stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SAMPLES,
                callback=cb,
                device=DEVICE_INDEX,
            )
            self.input_stream.start()
        except Exception as e:
            print(f"[mic] error: {e!r}")
            self.set_state(State.IDLE, f"mic error: {e!r}")

    def stop_recording(self) -> None:
        if self.state != State.RECORDING:
            return
        if self.input_stream:
            try:
                self.input_stream.stop()
                self.input_stream.close()
            except Exception:
                pass
            self.input_stream = None
        if self.ws and self.loop:
            asyncio.run_coroutine_threadsafe(
                self.ws.send(json.dumps({"type": "ptt_end"})), self.loop,
            )
        self.set_state(State.THINKING)

    # -------- tray actions --------
    def quit(self, *_) -> None:
        if self.server_proc:
            try:
                self.server_proc.terminate()
                self.server_proc.wait(timeout=3)
            except Exception:
                try:
                    self.server_proc.kill()
                except Exception:
                    pass
        if self.icon:
            self.icon.stop()
        os._exit(0)


def install_hotkey(app: App) -> None:
    """Push-to-talk: start on first-down, stop on first-up of any combo key."""
    holding = {"v": False}

    def on_event(e: keyboard.KeyboardEvent) -> None:
        active = (
            keyboard.is_pressed("ctrl")
            and keyboard.is_pressed("alt")
            and keyboard.is_pressed("space")
        ) if HOTKEY == "ctrl+alt+space" else _is_combo_pressed(HOTKEY)
        if active and not holding["v"]:
            holding["v"] = True
            app.start_recording()
        elif not active and holding["v"]:
            holding["v"] = False
            app.stop_recording()

    keyboard.hook(on_event)


def _is_combo_pressed(combo: str) -> bool:
    keys = [k.strip() for k in combo.split("+")]
    try:
        return all(keyboard.is_pressed(k) for k in keys)
    except Exception:
        return False


def main() -> None:
    print(f"[voice-buddy] hotkey: hold {HOTKEY}")
    print(f"[voice-buddy] bridge: {URI}")
    print(f"[voice-buddy] mic device: {'default' if DEVICE_INDEX is None else DEVICE_INDEX}")

    app = App()

    if AUTOSTART_SERVER and not is_bridge_up():
        app.server_proc = spawn_server()
        atexit.register(app.quit)

    threading.Thread(target=lambda: asyncio.run(app.run_async()), daemon=True).start()
    install_hotkey(app)

    menu = pystray.Menu(
        pystray.MenuItem(lambda i: f"State: {app.state.value}", None, enabled=False),
        pystray.MenuItem(lambda i: f"Hotkey: {HOTKEY}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", app.quit),
    )
    icon = pystray.Icon(
        "voice-buddy",
        make_icon(COLORS[State.DISCONNECTED]),
        "voice-buddy: starting",
        menu,
    )
    app.icon = icon
    icon.run()


if __name__ == "__main__":
    main()
