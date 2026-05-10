"""
korvo-voice-buddy bridge.

WebSocket server: receives PCM audio from a client (KORVO firmware or test
laptop client), transcribes via faster-whisper, captures the screen, asks
an LLM (Claude / OpenAI / MiniMax / Ollama / custom OpenAI-compatible),
synthesizes a reply via edge-tts, streams MP3 back to the client.

Protocol: see ../docs/protocol.md
"""
from __future__ import annotations

import asyncio
import base64
import ctypes
import ctypes.wintypes
import io
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional

import edge_tts
import mss
import numpy as np
from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from faster_whisper import WhisperModel
from openai import AsyncOpenAI
from PIL import Image, ImageDraw
from websockets.asyncio.server import ServerConnection, serve

import rules
import tools as toolslib

load_dotenv()

# ---------------------- LLM provider selection ----------------------
PROVIDER = os.environ.get("LLM_PROVIDER", "skip").lower()
VALID_PROVIDERS = {"claude", "openai", "minimax", "deepseek", "xiaomi", "ollama", "custom", "skip"}
if PROVIDER not in VALID_PROVIDERS:
    raise SystemExit(f"LLM_PROVIDER={PROVIDER!r} invalid. Choose one of {VALID_PROVIDERS}.")

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-4-6")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
MINIMAX_MODEL = os.environ.get("MINIMAX_MODEL", "MiniMax-M2.7")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash")
XIAOMI_MODEL = os.environ.get("XIAOMI_MODEL", "mimo-v2-omni")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5vl:7b")
CUSTOM_MODEL = os.environ.get("CUSTOM_MODEL", "")

OPENAI_COMPAT_PROVIDERS = {
    "openai": (
        os.environ.get("OPENAI_API_KEY", ""),
        None,  # default base_url
        OPENAI_MODEL,
    ),
    "minimax": (
        os.environ.get("MINIMAX_API_KEY", ""),
        os.environ.get("MINIMAX_BASE_URL", "https://api.minimaxi.com/v1"),
        MINIMAX_MODEL,
    ),
    "deepseek": (
        os.environ.get("DEEPSEEK_API_KEY", ""),
        os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        DEEPSEEK_MODEL,
    ),
    "xiaomi": (
        os.environ.get("XIAOMI_API_KEY", ""),
        os.environ.get("XIAOMI_BASE_URL", "https://api.xiaomimimo.com/v1"),
        XIAOMI_MODEL,
    ),
    "ollama": (
        "ollama",  # any non-empty string; Ollama doesn't check
        os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
        OLLAMA_MODEL,
    ),
    "custom": (
        os.environ.get("CUSTOM_API_KEY", ""),
        os.environ.get("CUSTOM_BASE_URL", ""),
        CUSTOM_MODEL,
    ),
}

claude_client: Optional[AsyncAnthropic] = None
oai_client: Optional[AsyncOpenAI] = None
oai_model: str = ""

if PROVIDER == "claude":
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise SystemExit("LLM_PROVIDER=claude but ANTHROPIC_API_KEY not set.")
    claude_client = AsyncAnthropic(api_key=key)
    print(f"[boot] LLM: Claude ({CLAUDE_MODEL})")
elif PROVIDER in OPENAI_COMPAT_PROVIDERS:
    key, base_url, model = OPENAI_COMPAT_PROVIDERS[PROVIDER]
    if not key:
        raise SystemExit(f"LLM_PROVIDER={PROVIDER} but its API key is empty.")
    if not model:
        raise SystemExit(f"LLM_PROVIDER={PROVIDER} but its model name is empty.")
    if PROVIDER == "custom" and not base_url:
        raise SystemExit("LLM_PROVIDER=custom but CUSTOM_BASE_URL is empty.")
    oai_client = AsyncOpenAI(api_key=key, base_url=base_url) if base_url else AsyncOpenAI(api_key=key)
    oai_model = model
    print(f"[boot] LLM: {PROVIDER} ({model}) base_url={base_url or 'default'}")
elif PROVIDER == "skip":
    print("[boot] LLM: SKIP (echo transcript via TTS)")

# ---------------------- OCR / vision routing ----------------------
VISION_PROVIDERS = {"claude", "openai", "xiaomi", "ollama"}  # known to accept images
# NOTE: deepseek-v4 is "text-only at preview" (per official docs as of 2026-05);
# multimodal announced but not yet on the API. Treat as text-only -> OCR path.
# Xiaomi MiMo-V2-Omni: 262K ctx, native multimodal -> vision path.
_use_ocr_env = os.environ.get("USE_OCR", "auto").strip().lower()
if _use_ocr_env == "auto":
    USE_OCR = PROVIDER not in (VISION_PROVIDERS | {"skip"})
else:
    USE_OCR = _use_ocr_env == "1"
OCR_MAX_CHARS = int(os.environ.get("OCR_MAX_CHARS", "4000"))
STRIP_THINK = os.environ.get("STRIP_THINK", "1") == "1"
print(f"[boot] OCR mode: {'ON (text-only LLM)' if USE_OCR else 'OFF (vision LLM)'}")
print(f"[boot] strip <think>: {STRIP_THINK}")

_ocr_engine = None


def get_ocr():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        print("[boot] loading RapidOCR ...")
        _ocr_engine = RapidOCR()
        print("[boot] OCR ready")
    return _ocr_engine


def extract_screen_text(jpeg_bytes: bytes) -> str:
    img = Image.open(io.BytesIO(jpeg_bytes))
    arr = np.array(img)
    result, _ = get_ocr()(arr)
    if not result:
        return ""
    text = "\n".join(line[1] for line in result)
    if len(text) > OCR_MAX_CHARS:
        text = text[:OCR_MAX_CHARS] + "\n... [truncated]"
    return text


_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def strip_think(text: str) -> str:
    if not STRIP_THINK:
        return text
    return _THINK_RE.sub("", text).strip()


# ---------------------- Other config ----------------------
HOST = os.environ.get("BRIDGE_HOST", "0.0.0.0")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "large-v3")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cuda")
WHISPER_COMPUTE = os.environ.get("WHISPER_COMPUTE", "float16")
WHISPER_LANG = os.environ.get("WHISPER_LANG", "zh")
TTS_VOICE = os.environ.get("TTS_VOICE", "zh-CN-XiaoxiaoNeural")

SAMPLE_RATE = 16_000
MAX_SCREEN_DIM = int(os.environ.get("MAX_SCREEN_DIM", "1280"))
MULTI_MONITOR = os.environ.get("MULTI_MONITOR", "0") == "1"
TOOLS_ENABLED = os.environ.get("TOOLS_ENABLED", "1") == "1"

SYSTEM_PROMPT = (
    "你是一个坐在用户桌面上的语音助手。用户会问你屏幕上的内容。"
    "回答要短、口语化，**控制在两句话以内**，因为会被合成语音念出来。"
    "不要用 markdown、列表、代码块。"
    "\n\n**重要：截图上如果有大红色圆圈+十字线**，那就是用户**鼠标光标的实际位置**。"
    "用户问鼠标在哪、附近内容是什么时，**直接看红色标记的位置**，不要凭空猜或者去查文件。"
)
if TOOLS_ENABLED:
    SYSTEM_PROMPT += (
        "\n\n你有这些工具可以调用："
        "\n- web_search(query): 联网搜索（拿到结果列表 + 摘要）"
        "\n- fetch_url(url): **静默** 后台抓页面内容（不弹浏览器窗口），返回纯文本。"
        "\n- open_url(url): **弹出可见浏览器窗口** 打开网页。**只在用户明确说"
        "'打开/给我看/show me'时用**，其他情况一律用 fetch_url。"
        "\n- list_dir(path): 列目录"
        "\n- read_file(path): 读文本文件"
        "\n工具使用原则："
        "\n  - 能用 fetch_url 解决就不要 open_url（避免打扰用户）。"
        "\n  - **节制调用工具**。最多 2-3 次足够，**不要刨根问底反复搜索**。"
        "\n  - 哪怕只搜到部分信息也要给用户一个可操作的回答，**别只闷头搜不答**。"
        "\n  - 工具结果出来后，用一两句话告诉用户结论，不要复读工具原始输出。"
    )
print(f"[boot] tools enabled: {TOOLS_ENABLED}")

# ---------------------- Whisper ----------------------
print(f"[boot] loading faster-whisper {WHISPER_MODEL} on {WHISPER_DEVICE}/{WHISPER_COMPUTE} ...")
whisper = WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE)
print(f"[boot] whisper ready")


@dataclass
class PendingOp:
    """A tool call awaiting voice confirmation."""
    tool_name: str
    args: dict


@dataclass
class Session:
    ws: ServerConnection
    pcm_chunks: list[bytes] = field(default_factory=list)
    recording: bool = False
    # Text-only conversation history. Image is only attached to the current turn.
    history: list[dict] = field(default_factory=list)  # [{role, text}]
    # Tool call awaiting "确认" from user voice.
    pending_op: Optional[PendingOp] = None

    async def send_json(self, obj: dict) -> None:
        await self.ws.send(json.dumps(obj, ensure_ascii=False))


def get_cursor_pos() -> Optional[tuple[int, int]]:
    """Return absolute screen (x, y) of the mouse cursor on Windows, or None."""
    if os.name != "nt":
        return None
    try:
        pt = ctypes.wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    return None


def _draw_cursor_marker(img: Image.Image, cx: int, cy: int) -> None:
    draw = ImageDraw.Draw(img)
    r = 40
    draw.ellipse((cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4),
                 outline="white", width=6)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r),
                 outline="red", width=6)
    for w_extra, color in [(2, "white"), (0, "red")]:
        draw.line((cx - r - 30, cy, cx + r + 30, cy), fill=color, width=4 + w_extra)
        draw.line((cx, cy - r - 30, cx, cy + r + 30), fill=color, width=4 + w_extra)
    draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill="red")


def capture_screens() -> tuple[list[bytes], dict]:
    """Capture each monitor as a SEPARATE JPEG. The cursor crosshair is drawn
    on whichever monitor it currently sits on.

    Returns (jpegs, meta) where:
      jpegs = [bytes, bytes, ...]  one per monitor
      meta = {
        "cursor_abs": (x,y) or None,
        "screens": [
          {"idx": 1, "label": "...", "size": (w,h), "is_primary": True,
           "cursor_on": (cx,cy) or None}, ...
        ],
      }
    """
    cursor_abs = get_cursor_pos()
    jpegs: list[bytes] = []
    screens: list[dict] = []
    with mss.MSS() as sct:
        if MULTI_MONITOR:
            mons = list(enumerate(sct.monitors[1:], start=1))
        else:
            mons = [(1, sct.monitors[1])]
        for idx, mon in mons:
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.rgb)
            ow, oh = img.size

            cur_on: Optional[tuple[int, int]] = None
            if cursor_abs is not None:
                cx = cursor_abs[0] - mon["left"]
                cy = cursor_abs[1] - mon["top"]
                if 0 <= cx < ow and 0 <= cy < oh:
                    cur_on = (cx, cy)
                    _draw_cursor_marker(img, cx, cy)

            if max(img.size) > MAX_SCREEN_DIM:
                s = MAX_SCREEN_DIM / max(img.size)
                img = img.resize((int(img.width * s), int(img.height * s)),
                                 Image.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            jpegs.append(buf.getvalue())
            screens.append({
                "idx": idx,
                "label": mon.get("name", f"Monitor {idx}"),
                "size": (ow, oh),
                "is_primary": bool(mon.get("is_primary", idx == 1)),
                "cursor_on": cur_on,
            })
    return jpegs, {"cursor_abs": cursor_abs, "screens": screens}


def cursor_hint(meta: dict) -> str:
    screens = meta.get("screens", [])
    if not screens:
        return ""
    lines = ["屏幕列表:"]
    for s in screens:
        tag = "主屏" if s["is_primary"] else "副屏"
        w, h = s["size"]
        orient = "横" if w >= h else "竖"
        lines.append(f"  - 屏幕{s['idx']} ({tag}, {orient}{w}x{h}): {s['label']}")
    cur = meta.get("cursor_abs")
    if cur is None:
        return "\n".join(lines)
    on_screen = next((s for s in screens if s["cursor_on"]), None)
    if on_screen:
        lines.append(
            f"鼠标在 屏幕{on_screen['idx']} 上，已用红色大圆圈+十字标出位置。"
        )
    else:
        lines.append(f"鼠标在所有截图范围外，绝对坐标 {cur}。")
    return "\n".join(lines)


SILENCE_PEAK_THRESHOLD = float(os.environ.get("SILENCE_PEAK_THRESHOLD", "0.01"))


def transcribe(pcm_bytes: bytes) -> str:
    if not pcm_bytes:
        return ""
    audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    print(f"[audio] peak={peak:.3f} rms={rms:.4f} samples={len(audio)}")
    if peak < SILENCE_PEAK_THRESHOLD:
        # Below this Whisper large-v3 reliably hallucinates "请不吝点赞订阅..." etc.
        # Reject early so the user gets a clear "no signal" instead of garbage.
        return ""
    segments, _ = whisper.transcribe(audio, language=WHISPER_LANG, beam_size=1, vad_filter=False)
    return "".join(s.text for s in segments).strip()


# ---------------------- LLM backends ----------------------
async def ask_claude(history: list[dict], user_text: str, screen_jpegs: list[bytes]) -> str:
    msgs: list[dict] = []
    for h in history:
        msgs.append({"role": h["role"], "content": h["text"]})
    content: list[dict] = []
    for jpg in screen_jpegs:
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(jpg).decode(),
            },
        })
    content.append({"type": "text", "text": user_text})
    msgs.append({"role": "user", "content": content})
    resp = await claude_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=512,
        system=SYSTEM_PROMPT,
        messages=msgs,
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


async def ask_openai_compat(
    history: list[dict],
    user_text: str,
    screen_jpegs: list[bytes],
    ocr_text: Optional[str],
    session: "Session",
) -> str:
    """Returns either the final answer text, or a confirmation prompt string
    if a tool requires user voice confirmation (session.pending_op gets set)."""
    msgs: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for h in history:
        msgs.append({"role": h["role"], "content": h["text"]})
    if USE_OCR:
        if ocr_text:
            content_text = (
                f"【屏幕上识别到的文字】\n{ocr_text}\n\n"
                f"【用户的问题】\n{user_text}"
            )
        else:
            content_text = user_text
        msgs.append({"role": "user", "content": content_text})
    else:
        content_blocks: list[dict] = []
        for jpg in screen_jpegs:
            data_url = f"data:image/jpeg;base64,{base64.b64encode(jpg).decode()}"
            content_blocks.append({
                "type": "image_url",
                "image_url": {"url": data_url},
            })
        content_blocks.append({"type": "text", "text": user_text})
        msgs.append({"role": "user", "content": content_blocks})

    tools_kw = {"tools": toolslib.TOOLS_SPEC} if TOOLS_ENABLED else {}
    MAX_TOOL_ROUNDS = 6  # 5 tool rounds + 1 forced final-answer round

    for round_idx in range(MAX_TOOL_ROUNDS):
        is_last = (round_idx == MAX_TOOL_ROUNDS - 1)
        if is_last and tools_kw:
            # Final round: don't expose tools so model MUST emit a text answer.
            msgs.append({
                "role": "user",
                "content": (
                    "（工具调用次数已用完，请基于到目前为止收集到的信息，"
                    "用一两句话直接给我最终回答，不要再调用工具。）"
                ),
            })
            call_kw = {}
        else:
            call_kw = tools_kw

        resp = await oai_client.chat.completions.create(
            model=oai_model,
            messages=msgs,
            max_tokens=4096,
            **call_kw,
        )
        choice_msg = resp.choices[0].message
        if is_last or not (TOOLS_ENABLED and choice_msg.tool_calls):
            return strip_think((choice_msg.content or "").strip()) or "（没生成回答）"

        # Record assistant tool-call request. DeepSeek's reasoning models
        # require the `reasoning_content` field to be echoed back on the next
        # turn, otherwise it returns 400 "reasoning_content must be passed back".
        assistant_msg: dict = {
            "role": "assistant",
            "content": choice_msg.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in choice_msg.tool_calls
            ],
        }
        reasoning = getattr(choice_msg, "reasoning_content", None)
        if reasoning:
            assistant_msg["reasoning_content"] = reasoning
        msgs.append(assistant_msg)

        confirmation_needed: Optional[toolslib.ToolResult] = None
        for tc in choice_msg.tool_calls:
            fn = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except Exception:
                args = {}
            print(f"[tool] {fn}({args})")
            result = await asyncio.to_thread(toolslib.dispatch, fn, args)
            if result.needs_confirmation and confirmation_needed is None:
                confirmation_needed = result
                # Capture the pending op for the next voice turn.
                session.pending_op = PendingOp(
                    tool_name=result.pending_tool,
                    args=result.pending_args or {},
                )
            msgs.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": result.to_llm(),
            })

        # NOTE: previously we stripped the image after the first round to avoid
        # an occasional "Multimodal data is corrupted" error on MiMo. That kills
        # vision-based reasoning in the forced-answer round, so we keep the image.
        # If corruption recurs, we'll handle it via retry instead.

        if confirmation_needed is not None:
            # Don't ask LLM to finalize; speak a confirmation prompt directly.
            path = confirmation_needed.pending_args.get("path", "?") if confirmation_needed.pending_args else "?"
            return f"我想{confirmation_needed.pending_tool} {path}，超出白名单了，确认还是取消？"

    return "（异常：tool 循环退出）"  # unreachable: is_last always returns


async def run_pending_op(session: "Session") -> str:
    """Execute the pending tool with confirmed=True and return a short summary."""
    op = session.pending_op
    session.pending_op = None
    if op is None:
        return ""
    print(f"[tool] CONFIRMED {op.tool_name}({op.args})")
    result = await asyncio.to_thread(toolslib.dispatch, op.tool_name, op.args, confirmed=True)
    # Ask the LLM to summarize the result naturally for TTS.
    msgs = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"我刚才确认了 {op.tool_name}({op.args})。工具结果如下，"
                "用一两句话告诉我重点：\n\n" + result.to_llm()[:8000]
            ),
        },
    ]
    resp = await oai_client.chat.completions.create(
        model=oai_model, messages=msgs, max_tokens=512,
    )
    return strip_think((resp.choices[0].message.content or "").strip()) or "完成了。"


async def ask_llm(
    history: list[dict],
    user_text: str,
    screen_jpegs: list[bytes],
    ocr_text: Optional[str],
    session: "Session",
) -> str:
    if PROVIDER == "claude":
        return await ask_claude(history, user_text, screen_jpegs)
    if PROVIDER in OPENAI_COMPAT_PROVIDERS:
        return await ask_openai_compat(history, user_text, screen_jpegs, ocr_text, session)
    raise RuntimeError(f"ask_llm called for provider={PROVIDER}")


async def stream_tts(session: Session, text: str) -> None:
    await session.send_json({"type": "speaking_start", "mime": "audio/mpeg"})
    communicator = edge_tts.Communicate(text, TTS_VOICE)
    async for chunk in communicator.stream():
        if chunk["type"] == "audio":
            await session.ws.send(chunk["data"])
    await session.send_json({"type": "speaking_end"})


async def handle_turn(session: Session) -> None:
    pcm = b"".join(session.pcm_chunks)
    session.pcm_chunks.clear()
    dur_ms = len(pcm) // 2 * 1000 // SAMPLE_RATE
    print(f"[turn] got {dur_ms} ms of audio")
    if dur_ms < 300:
        await session.send_json({"type": "error", "stage": "stt", "msg": "audio too short"})
        return

    t0 = time.perf_counter()
    user_text = await asyncio.to_thread(transcribe, pcm)
    print(f"[stt] {time.perf_counter() - t0:.2f}s: {user_text!r}")
    await session.send_json({"type": "stt_final", "text": user_text})
    if not user_text:
        await session.send_json({"type": "error", "stage": "stt", "msg": "empty transcript"})
        return

    # Pending confirmation? Handle that BEFORE rules/LLM.
    if session.pending_op is not None:
        if toolslib.is_confirm(user_text):
            await session.send_json({"type": "thinking"})
            try:
                reply = await run_pending_op(session)
            except Exception as e:
                print(f"[tool] confirm exec ERROR: {e!r}")
                session.pending_op = None
                await session.send_json({"type": "error", "stage": "llm", "msg": str(e)})
                return
            await stream_tts(session, reply)
            return
        if toolslib.is_cancel(user_text):
            session.pending_op = None
            await stream_tts(session, "已取消")
            return
        # Anything else: drop pending, treat as new query.
        print(f"[tool] pending dropped (no confirm/cancel keyword): {user_text!r}")
        session.pending_op = None

    # Hardcoded rules first — bypass LLM if a rule matches.
    rule_hit = rules.match(user_text)
    if rule_hit:
        if rule_hit.play_file:
            await session.send_json({"type": "play_file", "path": rule_hit.play_file})
        if rule_hit.text:
            await stream_tts(session, rule_hit.text)
        return

    await session.send_json({"type": "thinking"})
    if PROVIDER == "skip":
        reply = f"你刚才说：{user_text}"
        print(f"[skip] echo: {reply!r}")
    else:
        t0 = time.perf_counter()
        screens, screen_meta = await asyncio.to_thread(capture_screens)
        hint = cursor_hint(screen_meta)
        total_kb = sum(len(s) for s in screens) // 1024
        print(f"[screen] {time.perf_counter() - t0:.2f}s, {len(screens)} screens, {total_kb} KB")
        for s in screen_meta.get("screens", []):
            print(f"  - 屏幕{s['idx']}({s['label']}) {s['size']} cursor={s['cursor_on']}")
        # Attach screen-layout + cursor hint to user_text.
        if hint:
            user_text = user_text + "\n\n" + hint

        ocr_text: Optional[str] = None
        if USE_OCR:
            t0 = time.perf_counter()
            # OCR only the first screen (cheap; multi-screen OCR is expensive).
            ocr_text = await asyncio.to_thread(extract_screen_text, screens[0])
            preview = ocr_text[:120].replace("\n", " ") if ocr_text else ""
            print(f"[ocr] {time.perf_counter() - t0:.2f}s, {len(ocr_text)} chars: {preview!r}")

        t0 = time.perf_counter()
        try:
            reply = await ask_llm(session.history, user_text, screens, ocr_text, session)
        except Exception as e:
            print(f"[llm] ERROR: {e!r}")
            await session.send_json({"type": "error", "stage": "llm", "msg": str(e)})
            # Also speak a short user-facing error so they're not left in silence.
            short = type(e).__name__
            await stream_tts(session, f"出错了：{short}。请再问一次。")
            return
        print(f"[llm/{PROVIDER}] {time.perf_counter() - t0:.2f}s: {reply!r}")
        # Append text-only to history.
        session.history.append({"role": "user", "text": user_text})
        session.history.append({"role": "assistant", "text": reply})
        if len(session.history) > 12:
            del session.history[: len(session.history) - 12]

    t0 = time.perf_counter()
    await stream_tts(session, reply)
    print(f"[tts] {time.perf_counter() - t0:.2f}s, done")


async def handle_client(ws: ServerConnection) -> None:
    peer = ws.remote_address
    print(f"[conn] {peer} connected")
    session = Session(ws=ws)
    try:
        async for msg in ws:
            if isinstance(msg, bytes):
                if session.recording:
                    session.pcm_chunks.append(msg)
                continue
            try:
                evt = json.loads(msg)
            except json.JSONDecodeError:
                continue
            kind = evt.get("type")
            if kind == "hello":
                await session.send_json({"type": "ack"})
            elif kind == "ping":
                await session.send_json({"type": "pong"})
            elif kind == "ptt_start":
                session.recording = True
                session.pcm_chunks.clear()
            elif kind == "ptt_end":
                session.recording = False
                await handle_turn(session)
            elif kind == "cancel":
                session.recording = False
                session.pcm_chunks.clear()
    except Exception as e:
        print(f"[conn] {peer} error: {e!r}")
    finally:
        print(f"[conn] {peer} closed")


async def main() -> None:
    if USE_OCR:
        # Warm up RapidOCR + run a dummy 32x32 image so the model loads now,
        # not on the first user turn (saves ~30s of awkward silence).
        print("[boot] warming up OCR ...")
        dummy = Image.new("RGB", (32, 32), (255, 255, 255))
        buf = io.BytesIO()
        dummy.save(buf, format="JPEG")
        await asyncio.to_thread(extract_screen_text, buf.getvalue())
        print("[boot] OCR warm")
    print(f"[boot] bridge listening on ws://{HOST}:{PORT}")
    async with serve(handle_client, HOST, PORT, max_size=8 * 1024 * 1024):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
