"""Sanity probe: text + vision call to MiniMax. Reports what works."""
import asyncio
import base64
import io
import os
import sys

from dotenv import load_dotenv
from openai import AsyncOpenAI
from PIL import Image

load_dotenv()

KEY = os.environ["MINIMAX_API_KEY"]
URL = os.environ.get("MINIMAX_BASE_URL", "https://api.minimaxi.com/v1")
MODEL = os.environ.get("MINIMAX_MODEL", "MiniMax-M2.7")

client = AsyncOpenAI(api_key=KEY, base_url=URL)


def tiny_jpeg() -> str:
    """Make a 100x100 red square JPEG, return base64 data URL."""
    img = Image.new("RGB", (100, 100), (220, 50, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


async def text_only() -> None:
    print(f"\n[1/2] text-only call to {MODEL} ...")
    resp = await client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": "用一句话说你好"}],
        max_tokens=64,
    )
    print(f"   reply: {resp.choices[0].message.content!r}")


async def with_image() -> None:
    print(f"\n[2/2] vision call to {MODEL} (red 100x100 square) ...")
    resp = await client.chat.completions.create(
        model=MODEL,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": tiny_jpeg()}},
                {"type": "text", "text": "图片里是什么颜色？一句话回答。"},
            ],
        }],
        max_tokens=64,
    )
    print(f"   reply: {resp.choices[0].message.content!r}")


async def probe_vision(model_name: str) -> bool:
    """Test whether `model_name` actually USES the image (not just accepts the schema)."""
    print(f"\n--- vision probe: {model_name} ---")
    try:
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": tiny_jpeg()}},
                    {"type": "text", "text": "What color is this image? Answer with one word."},
                ],
            }],
            max_tokens=32,
        )
        text = (resp.choices[0].message.content or "").lower()
        print(f"   reply: {text!r}")
        looks_red = any(k in text for k in ("red", "红"))
        return looks_red
    except Exception as e:
        print(f"   FAILED: {e!r}")
        return False


async def main() -> None:
    print(f"endpoint: {URL}")
    print(f"primary model: {MODEL}\n")
    candidates = [MODEL, "MiniMax-VL-01", "abab6.5-chat", "abab6.5s-chat"]
    seen: set[str] = set()
    results: dict[str, bool] = {}
    for m in candidates:
        if m in seen:
            continue
        seen.add(m)
        results[m] = await probe_vision(m)
    print("\n=== vision capability summary ===")
    for m, ok in results.items():
        print(f"   {m:25s} {'YES' if ok else 'no'}")
    winners = [m for m, ok in results.items() if ok]
    if winners:
        print(f"\nRecommend: MINIMAX_MODEL={winners[0]}")
    else:
        print("\nNo MiniMax model accepted the image. Try a non-MiniMax provider.")


if __name__ == "__main__":
    asyncio.run(main())
