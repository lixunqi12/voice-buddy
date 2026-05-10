"""Capture current screen -> OCR -> MiniMax -> strip <think> -> print final answer."""
import asyncio
import io
import os
import re
import time

import mss
import numpy as np
from dotenv import load_dotenv
from openai import AsyncOpenAI
from PIL import Image

load_dotenv()

KEY = os.environ["MINIMAX_API_KEY"]
URL = os.environ.get("MINIMAX_BASE_URL", "https://api.minimaxi.com/v1")
MODEL = os.environ.get("MINIMAX_MODEL", "MiniMax-M2.7")

QUESTION = "用一句话告诉我屏幕上当前是什么内容、用户在做什么。"

THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def grab_screen() -> bytes:
    with mss.mss() as sct:
        raw = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    if max(img.size) > 1280:
        s = 1280 / max(img.size)
        img = img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def ocr(jpeg: bytes) -> str:
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    arr = np.array(Image.open(io.BytesIO(jpeg)))
    result, _ = engine(arr)
    if not result:
        return ""
    return "\n".join(line[1] for line in result)


async def main() -> None:
    print(f"endpoint: {URL}")
    print(f"model:    {MODEL}")
    print(f"question: {QUESTION}\n")

    t0 = time.perf_counter()
    jpeg = grab_screen()
    print(f"[1] screenshot: {time.perf_counter()-t0:.2f}s, {len(jpeg)//1024} KB")

    t0 = time.perf_counter()
    text = ocr(jpeg)
    print(f"[2] OCR: {time.perf_counter()-t0:.2f}s, {len(text)} chars")
    print(f"    preview: {text[:200]!r}")

    client = AsyncOpenAI(api_key=KEY, base_url=URL)
    prompt = f"【屏幕上识别到的文字】\n{text}\n\n【用户的问题】\n{QUESTION}"

    t0 = time.perf_counter()
    resp = await client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": "你是用户桌面上的语音助手。回答要短，控制在两句话以内，不要 markdown。"},
            {"role": "user", "content": prompt},
        ],
        max_tokens=4096,
    )
    raw = resp.choices[0].message.content or ""
    print(f"[3] MiniMax: {time.perf_counter()-t0:.2f}s, {len(raw)} chars raw")

    clean = THINK_RE.sub("", raw).strip()
    print(f"\n=== FINAL ANSWER (after <think> strip) ===")
    print(clean)
    print(f"\n(stripped {len(raw) - len(clean)} chars of reasoning)")


if __name__ == "__main__":
    asyncio.run(main())
