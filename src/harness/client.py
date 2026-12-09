import httpx 
import os 
import asyncio
import json
from dotenv import load_dotenv

load_dotenv()


# client.stream(
#     "https://openrouter.ai/api/v1/chat/completions",
#     headers={
#         "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"
#     },
#     json={
#         "model": os.environ["MODEL_ID"],
#         "messages": [
#             {
#                 "role": "user",
#                 "content": "Explain Python generators."
#             }
#         ]
#     },
#     timeout=60.0
# ) as response:
#     print(chunk, end="", flush=True)
    
async def main():
    async with httpx.AsyncClient() as client:
        async with client.stream(
            "POST",
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"
            },
            json={
                "model": os.environ["MODEL_ID"],
                "stream": True,
                "messages": [
                    {
                        "role": "user",
                        "content": "Explain Python generators."
                    }
                ]
            },
            timeout=60.0,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    break
                content = json.loads(data)["choices"][0]["delta"].get("content")
                if content:
                    print(content, end="", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
# response.raise_for_status()


# data = response.json()

# print(data["choices"][0]["message"]["content"])

