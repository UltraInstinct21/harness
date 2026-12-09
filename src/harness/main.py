import asyncio

async def stream():
    for word in ["Hello", " from", " the", " agent"]:
        await asyncio.sleep(0.5)
        yield word

async def main():
    async for chunk in stream():
        print(chunk, end="", flush=True)

asyncio.run(main())