"""Plain text probe for DeepSeek now that balance is topped up."""
import asyncio
import os
import time
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()

client = AsyncOpenAI(
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
)


async def main() -> None:
    for m in ("deepseek-v4-flash", "deepseek-v4-pro"):
        t0 = time.perf_counter()
        try:
            r = await client.chat.completions.create(
                model=m,
                messages=[
                    {"role": "system", "content": "你是桌面语音助手，回答控制在两句以内。"},
                    {"role": "user", "content": "屏幕上识别到这些文字：'设置 / 帮助 / 退出'。用户问：这是个什么应用？"},
                ],
                max_tokens=200,
            )
            dt = time.perf_counter() - t0
            print(f"{m:25s} {dt:.2f}s: {r.choices[0].message.content!r}")
        except Exception as e:
            print(f"{m:25s} FAIL: {e!r}")


if __name__ == "__main__":
    asyncio.run(main())
