"""Verify DeepSeek-V4 supports OpenAI function calling format."""
import asyncio
import json
import os
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()
client = AsyncOpenAI(
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
)

TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}]


async def main() -> None:
    for model in ("deepseek-v4-flash", "deepseek-v4-pro"):
        print(f"\n--- {model} ---")
        try:
            r = await client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "What's the weather in Beijing? Use the tool."}],
                tools=TOOLS,
                max_tokens=200,
            )
            msg = r.choices[0].message
            if msg.tool_calls:
                tc = msg.tool_calls[0]
                print(f"  ✓ tool_call: {tc.function.name}({tc.function.arguments})")
            else:
                print(f"  ✗ no tool call, content: {msg.content!r}")
        except Exception as e:
            print(f"  FAILED: {e!r}")


if __name__ == "__main__":
    asyncio.run(main())
