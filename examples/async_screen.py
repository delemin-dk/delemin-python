"""Async: companies in Aarhus (municipality 751) with at least 100 employees."""

import asyncio

from delemin import AsyncDelemin


async def main() -> None:
    async with AsyncDelemin() as delemin:
        rows = await delemin.screen_companies(municipalities="751", employees_min=100, limit=20)
        print(rows["data"])


asyncio.run(main())
