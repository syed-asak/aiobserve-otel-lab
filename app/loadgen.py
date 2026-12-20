import asyncio
import logging
import os
import random
import time

import httpx
from opentelemetry.trace import Status, StatusCode

from app.telemetry import configure_telemetry


tracer, meter = configure_telemetry()
log = logging.getLogger("load-generator")
generated = meter.create_counter("demo.loadgen.requests", unit="{request}")
latency = meter.create_histogram("demo.loadgen.duration", unit="ms")


async def send(client: httpx.AsyncClient, gateway_url: str) -> None:
    scenario = random.choices(
        ["normal", "slow", "payment_error", "inventory_error", "db_error", "timeout"],
        weights=[65, 15, 6, 5, 4, 5],
        k=1,
    )[0]
    started = time.perf_counter()
    status_code = 0
    with tracer.start_as_current_span("loadgen.user_journey") as span:
        span.set_attribute("demo.scenario", scenario)
        try:
            if random.random() < 0.2:
                response = await client.get(f"{gateway_url}/api/products")
            else:
                response = await client.post(f"{gateway_url}/api/orders", params={"scenario": scenario})
            status_code = response.status_code
            if response.status_code >= 400:
                span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            log.exception("generated request failed", extra={"scenario": scenario})
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            attributes = {"demo.scenario": scenario, "http.response.status_code": status_code}
            generated.add(1, attributes)
            latency.record(duration_ms, attributes)
            log.info("generated request", extra={"scenario": scenario, "status_code": status_code})


async def run() -> None:
    gateway_url = os.getenv("GATEWAY_URL", "http://gateway:8080")
    mode = os.getenv("LOAD_MODE", "continuous")
    interval = float(os.getenv("LOAD_INTERVAL_SECONDS", "1"))
    iterations = int(os.getenv("LOAD_ITERATIONS", "120"))
    concurrency = int(os.getenv("LOAD_CONCURRENCY", "3"))

    async with httpx.AsyncClient(timeout=6.0) as client:
        if mode == "burst":
            for _ in range(iterations):
                await asyncio.gather(*(send(client, gateway_url) for _ in range(concurrency)))
            await asyncio.sleep(6)
            return

        while True:
            await asyncio.gather(*(send(client, gateway_url) for _ in range(concurrency)))
            await asyncio.sleep(interval)
