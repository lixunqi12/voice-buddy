"""Sanity probe for DeepSeek: list available models + vision capability test."""
import asyncio
import base64
import io
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI
from PIL import Image

load_dotenv()

KEY = os.environ["DEEPSEEK_API_KEY"]
URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")

client = AsyncOpenAI(api_key=KEY, base_url=URL)


def red_jpeg_data_url() -> str:
    img = Image.new("RGB", (100, 100), (220, 50, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


async def list_models() -> None:
    print("\n=== AVAILABLE MODELS ===")
    try:
        models = await client.models.list()
        for m in models.data:
            print(f"  {m.id}")
    except Exception as e:
        print(f"  list failed: {e!r}")


async def probe_vision(model_name: str) -> bool:
    print(f"\n--- vision probe: {model_name} ---")
    try:
        resp = await client.chat.completions.create(
            model=model_name,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": red_jpeg_data_url()}},
                    {"type": "text", "text": "What color is this image? One word."},
                ],
            }],
            max_tokens=32,
        )
        text = (resp.choices[0].message.content or "").lower()
        print(f"   reply: {text!r}")
        return any(k in text for k in ("red", "红"))
    except Exception as e:
        print(f"   FAILED: {e!r}")
        return False


async def main() -> None:
    print(f"endpoint: {URL}")
    await list_models()
    candidates = [
        os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash"),
        "deepseek-v4-flash",
        "deepseek-v4-pro",
        "deepseek-vl",
        "deepseek-vl2",
        "deepseek-chat",
    ]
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
        print(f"\nRecommend: DEEPSEEK_MODEL={winners[0]}")
    else:
        print("\nNo DeepSeek model accepted the image. Likely vision API not yet on this account.")


if __name__ == "__main__":
    asyncio.run(main())
