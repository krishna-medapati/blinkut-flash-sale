"""Local load test (Python equivalent of loadtest/flash_sale.js for
machines without k6). Hammers one product and proves zero oversell
while measuring throughput/latency. Async VUs, like k6: all requests
are released together, so wall time measures the API, not client setup.

Run the API first, then:
  BASE_URL=http://localhost:8000 python loadtest/load_test.py
Env: VUS (default 200; try VUS=1000 STOCK=100 for the brief scenario),
STOCK (default 100). 429s mean waiting-room/rate-limit shedding kicked
in (lower WAITING_ROOM_THRESHOLD to demo it); 409 = clean sold-out.
Expected: exactly STOCK x 200, rest clean 409, available ends at 0.
"""
import asyncio
import os
import time
from collections import Counter

import httpx

BASE = os.getenv("BASE_URL", "http://localhost:8000")
VUS = int(os.getenv("VUS", "200"))
STOCK = int(os.getenv("STOCK", "100"))


async def main():
    # trust_env=False: ignore proxy env vars, test the API directly.
    async with httpx.AsyncClient(base_url=BASE, timeout=60,
                                 trust_env=False,
                                 limits=httpx.Limits(
                                     max_connections=VUS + 10)) as client:
        setup = await client.post("/api/eval/setup", json={
            "store_id": "load-store", "product_id": "hot-product",
            "stock": STOCK, "users": VUS})
        setup.raise_for_status()
        users = setup.json()["users"]

        async def attempt(i):
            start = time.perf_counter()
            r = await client.post("/api/cart/reserve", json={
                "store_id": "load-store", "product_id": "hot-product",
                "qty": 1},
                headers={"Authorization": f"Bearer {users[i]['token']}"})
            return r.status_code, (time.perf_counter() - start) * 1000

        wall_start = time.perf_counter()
        results = await asyncio.gather(*(attempt(i) for i in range(VUS)))
        wall = time.perf_counter() - wall_start

        codes = [c for c, _ in results]
        lat = sorted(ms for _, ms in results)
        def pct(q):
            return lat[min(len(lat) - 1, int(q * len(lat)))]
        p50, p95, p99 = pct(0.50), pct(0.95), pct(0.99)
        final = (await client.get("/api/stores/load-store/products")).json()
        print(f"VUs={VUS} stock={STOCK} wall={wall:.2f}s "
              f"rps={VUS / wall:.1f} p50={p50:.1f}ms "
              f"p95={p95:.1f}ms p99={p99:.1f}ms max={lat[-1]:.1f}ms")
        print(f"status codes: {dict(Counter(codes))}")
        print(f"200={codes.count(200)} 409={codes.count(409)} "
              f"other={len(codes) - codes.count(200) - codes.count(409)} "
              f"error_rate_excl_409="
              f"{(len(codes) - codes.count(200) - codes.count(409)) / len(codes):.2%}")
        print(f"final catalog: {final} (available must be 0, never negative)")
        assert codes.count(200) == STOCK, "OVERSELL or undersell!"
        assert final["products"][0]["available"] == 0
        print("PASS: zero oversell under load")


if __name__ == "__main__":
    asyncio.run(main())
