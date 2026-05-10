"""Xiaomi MiMo Token Plan: try CN + AMS endpoints, text + vision."""
import asyncio
import base64
import io
import os
from dotenv import load_dotenv
from openai import AsyncOpenAI
from PIL import Image

load_dotenv()

KEY = os.environ["XIAOMI_API_KEY"]

ENDPOINTS = [
    ("AMS (Europe)", "https://token-plan-ams.xiaomimimo.com/v1"),
    ("CN (China)",   "https://token-plan-cn.xiaomimimo.com/v1"),
    ("Singapore",    "https://token-plan-sg.xiaomimimo.com/v1"),
    ("Default API",  "https://api.xiaomimimo.com/v1"),
]


def red_url() -> str:
    img = Image.new("RGB", (100, 100), (220, 50, 50))
    buf = io.BytesIO(); img.save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


async def try_endpoint(name: str, url: str) -> bool:
    print(f"\n=== {name} : {url} ===")
    client = AsyncOpenAI(api_key=KEY, base_url=url)
    try:
        r = await client.chat.completions.create(
            model="MiMo-V2-Omni",
            messages=[{"role": "user", "content": "用一句话说你好"}],
            max_tokens=64,
        )
        print(f"  ✓ text OK: {r.choices[0].message.content!r}")
    except Exception as e:
        print(f"  ✗ text FAIL: {repr(e)[:200]}")
        return False
    try:
        r = await client.chat.completions.create(
            model="MiMo-V2-Omni",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": red_url()}},
                    {"type": "text", "text": "What color is this image? One word."},
                ],
            }],
            max_tokens=32,
        )
        t = (r.choices[0].message.content or "").lower()
        print(f"  ✓ vision: {t!r} -> sees red? {('red' in t) or ('红' in t)}")
    except Exception as e:
        print(f"  ✗ vision FAIL: {repr(e)[:200]}")
    return True


async def main() -> None:
    winners: list[tuple[str, str]] = []
    for name, url in ENDPOINTS:
        ok = await try_endpoint(name, url)
        if ok:
            winners.append((name, url))
    print("\n=== WORKING ENDPOINTS ===")
    for name, url in winners:
        print(f"  {name}: {url}")


if __name__ == "__main__":
    asyncio.run(main())
