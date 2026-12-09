import httpx 
import os 
import asyncio
import json
from dotenv import load_dotenv

load_dotenv()
    
async def main():
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    while True:
        try:
            prompt = input("\nEnter your prompt (or 'exit' to quit): ")
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            break
        messages.append({"role": "user", "content": prompt})
        chunks = []
        if prompt.lower() == "exit":
            break
        try:
            async with httpx.AsyncClient() as client:
                async with client.stream(
                    "POST",
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": model_id,
                        "stream": True,
                        "messages": [
                            {"role": msg["role"], "content": msg["content"]} for msg in messages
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
                        try:
                            payload = json.loads(data)
                            delta = payload["choices"][0]["delta"].get("content")
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue  # skip malformed or non-content chunks

                        if delta:
                            chunks.append(delta)
                            print(delta, end="", flush=True)
        
        except httpx.TimeoutException:
            print("\nRequest timed out. Try again.")
            messages.pop()  # undo the failed user message
        except httpx.HTTPStatusError as e:
            await e.response.aread()
            print(f"\nAPI error {e.response.status_code}: {e.response.text}")
            messages.pop()
        except httpx.RequestError as e:
            print(f"\nNetwork error: {e}")
            messages.pop()
        else:
            # Runs ONLY if no exception occurred in the try block
            messages.append({"role": "assistant", "content": "".join(chunks)})
if __name__ == "__main__":
    asyncio.run(main())