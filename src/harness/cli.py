import asyncio
import os
from contextlib import aclosing

import httpx
from dotenv import load_dotenv

from harness.client import LLMClient, StreamError

    
async def _run() -> None:
    
    load_dotenv()
    try: 
        api_key = os.environ["OPENROUTER_API_KEY"]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(f"Environment variable {e} not found. Please set it in your .env file.")
        return
    messages = []
    async with LLMClient(api_key=api_key, model_id=model_id) as client:
        print(
            "Welcome to the LLM Client. Type your prompt and press Enter. "
            "Type 'exit' to quit."
        )

        while True:
            try:
                prompt = input("\nEnter your prompt (or 'exit' to quit): ")
            except (KeyboardInterrupt, EOFError):
                print("\nExiting.")
                break
            if prompt.lower() == "exit":
                break
            messages.append({"role": "user", "content": prompt})
            chunks: list[str] = []
            try:
                print("\nModel response: ", end="", flush=True)
                async with aclosing(client.stream(messages)) as stream:
                    async for chunk in stream:
                        chunks.append(chunk)
                        print(chunk, end="", flush=True)
                print()
            except asyncio.CancelledError:
                print("\n[Stream cancelled]")
                if chunks:
                    messages.append({"role": "assistant", "content": "".join(chunks)})
                else:
                    messages.pop()
                raise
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
            except StreamError as e:
                print(f"\nStream error: {e}")
                messages.pop()
            else:
                # Runs ONLY if no exception occurred in the try block
                messages.append({"role": "assistant", "content": "".join(chunks)})
      
            
def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
