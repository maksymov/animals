import os

from redis.asyncio import Redis


async def check_redis():
    url = os.getenv("REDIS_URL")
    if not url:
        return "not_configured"
    client = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
    try:
        return "ok" if await client.ping() else "unavailable"
    finally:
        await client.aclose()
