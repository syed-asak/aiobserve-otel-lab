import asyncio
import logging
import os
import random
import time
import uuid
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException, Request
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.trace import Status, StatusCode
from sqlalchemy import create_engine, text

from app.telemetry import configure_telemetry


ROLE = os.getenv("SERVICE_ROLE", "gateway")
tracer, meter = configure_telemetry()
log = logging.getLogger(ROLE)

request_count = meter.create_counter(
    "demo.requests",
    unit="{request}",
    description="Application requests grouped by role and scenario",
)
failure_count = meter.create_counter(
    "demo.failures",
    unit="{failure}",
    description="Deliberately generated application failures",
)
order_count = meter.create_counter(
    "demo.orders",
    unit="{order}",
    description="Orders completed by the demo",
)
order_value = meter.create_histogram(
    "demo.order.value",
    unit="USD",
    description="Distribution of demo order values",
)
dependency_duration = meter.create_histogram(
    "demo.dependency.duration",
    unit="ms",
    description="Application-observed dependency latency",
)
active_requests = meter.create_up_down_counter(
    "demo.active_requests",
    unit="{request}",
    description="Requests currently executing",
)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://otel:otel-lab-password@postgres:5432/orders",
)
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://gateway:8080")
CHECKOUT_URL = os.getenv("CHECKOUT_URL", "http://checkout:8080")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:8080")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://payment:8080")
ORDERS_URL = os.getenv("ORDERS_URL", "http://orders:8080")

redis_client = redis.from_url(REDIS_URL, decode_responses=True)
db_engine = create_engine(DATABASE_URL, pool_pre_ping=True) if ROLE == "orders" else None
if db_engine is not None:
    SQLAlchemyInstrumentor().instrument(engine=db_engine)


def choose_scenario(scenario: str) -> str:
    if scenario != "random":
        return scenario
    return random.choices(
        ["normal", "slow", "payment_error", "inventory_error", "db_error", "timeout"],
        weights=[65, 15, 6, 5, 4, 5],
        k=1,
    )[0]


async def initialize_orders_table() -> None:
    if db_engine is None:
        return
    for attempt in range(1, 31):
        try:
            def create_table() -> None:
                with db_engine.begin() as connection:
                    connection.execute(text("""
                        CREATE TABLE IF NOT EXISTS demo_orders (
                            id VARCHAR(64) PRIMARY KEY,
                            scenario VARCHAR(32) NOT NULL,
                            amount DOUBLE PRECISION NOT NULL,
                            created_at TIMESTAMPTZ DEFAULT NOW()
                        )
                    """))

            await asyncio.to_thread(create_table)
            log.info("orders table ready")
            return
        except Exception:
            log.warning("database not ready; retrying", extra={"attempt": attempt})
            await asyncio.sleep(2)
    raise RuntimeError("database did not become ready")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if ROLE == "orders":
        await initialize_orders_table()
    if ROLE == "inventory":
        await redis_client.hset(
            "products",
            mapping={"sku-coffee": "42", "sku-mug": "18", "sku-shirt": "27"},
        )
    log.info("service started", extra={"role": ROLE})
    yield
    await redis_client.aclose()
    if db_engine is not None:
        db_engine.dispose()


app = FastAPI(title=f"AIObserve OTel Lab - {ROLE}", lifespan=lifespan)


@app.middleware("http")
async def record_request(request: Request, call_next):
    if request.url.path in {"/healthz", "/readyz"}:
        return await call_next(request)

    scenario = request.query_params.get("scenario", "none")
    attributes = {"service.role": ROLE, "http.route.raw": request.url.path, "demo.scenario": scenario}
    active_requests.add(1, attributes)
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        duration_ms = (time.perf_counter() - started) * 1000
        attributes["http.response.status_code"] = status_code
        request_count.add(1, attributes)
        dependency_duration.record(duration_ms, {"service.role": ROLE, "operation": "request"})
        active_requests.add(-1, attributes)
        log.info(
            "request completed",
            extra={"scenario": scenario, "status_code": status_code, "duration_ms": duration_ms},
        )


@app.get("/")
async def root():
    return {
        "project": "aiobserve-otel-lab",
        "service": ROLE,
        "scenarios": ["normal", "slow", "payment_error", "inventory_error", "db_error", "timeout", "random"],
    }


@app.get("/healthz")
async def health():
    return {"status": "healthy", "service": ROLE}


@app.get("/readyz")
async def ready():
    return {"status": "ready", "service": ROLE}


if ROLE == "gateway":
    @app.get("/api/products")
    async def products():
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(f"{INVENTORY_URL}/products")
            response.raise_for_status()
            return response.json()


    @app.post("/api/orders")
    async def create_order(scenario: str = "normal"):
        scenario = choose_scenario(scenario)
        order_id = str(uuid.uuid4())
        amount = round(random.uniform(10, 250), 2)
        product_id = random.choice(["sku-coffee", "sku-mug", "sku-shirt"])
        payload = {
            "order_id": order_id,
            "amount": amount,
            "product_id": product_id,
            "scenario": scenario,
        }
        with tracer.start_as_current_span("gateway.submit_order") as span:
            span.set_attribute("demo.scenario", scenario)
            span.set_attribute("order.id", order_id)
            span.set_attribute("product.id", product_id)
            try:
                timeout = 1.5 if scenario == "timeout" else 5.0
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(f"{CHECKOUT_URL}/checkout", json=payload)
                if response.status_code >= 400:
                    failure_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                    span.set_status(Status(StatusCode.ERROR, response.text[:200]))
                    raise HTTPException(status_code=response.status_code, detail=response.json())
                order_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                order_value.record(amount, {"currency": "USD", "demo.scenario": scenario})
                log.info("order accepted", extra={"scenario": scenario, "order_id": order_id})
                return response.json()
            except httpx.TimeoutException as exc:
                failure_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "checkout timed out"))
                log.exception("checkout timed out", extra={"scenario": scenario, "order_id": order_id})
                raise HTTPException(status_code=504, detail="checkout timed out") from exc


if ROLE == "checkout":
    @app.post("/checkout")
    async def checkout(payload: dict):
        scenario = payload["scenario"]
        with tracer.start_as_current_span("checkout.process_order") as span:
            span.set_attribute("demo.scenario", scenario)
            span.set_attribute("order.id", payload["order_id"])
            async with httpx.AsyncClient(timeout=5.0) as client:
                inventory_response, payment_response = await asyncio.gather(
                    client.post(f"{INVENTORY_URL}/reserve", json=payload),
                    client.post(f"{PAYMENT_URL}/charge", json=payload),
                )
                for dependency, response in (
                    ("inventory", inventory_response),
                    ("payment", payment_response),
                ):
                    if response.status_code >= 400:
                        failure_count.add(1, {"service.role": ROLE, "dependency": dependency, "demo.scenario": scenario})
                        span.set_status(Status(StatusCode.ERROR, f"{dependency} failed"))
                        log.error(
                            "checkout dependency failed",
                            extra={"scenario": scenario, "order_id": payload["order_id"], "dependency": dependency},
                        )
                        raise HTTPException(status_code=response.status_code, detail={"dependency": dependency, "response": response.text})

                orders_response = await client.post(f"{ORDERS_URL}/orders", json=payload)
                if orders_response.status_code >= 400:
                    failure_count.add(1, {"service.role": ROLE, "dependency": "orders", "demo.scenario": scenario})
                    span.set_status(Status(StatusCode.ERROR, "orders failed"))
                    raise HTTPException(status_code=503, detail={"dependency": "orders", "response": orders_response.text})

            return {
                "status": "completed",
                "order_id": payload["order_id"],
                "scenario": scenario,
            }


if ROLE == "inventory":
    @app.get("/products")
    async def list_products():
        with tracer.start_as_current_span("inventory.read_catalog"):
            products_data = await redis_client.hgetall("products")
            return {"products": [{"id": key, "stock": int(value)} for key, value in products_data.items()]}


    @app.post("/reserve")
    async def reserve(payload: dict):
        scenario = payload["scenario"]
        product_id = payload["product_id"]
        with tracer.start_as_current_span("inventory.reserve_stock") as span:
            span.set_attribute("demo.scenario", scenario)
            span.set_attribute("product.id", product_id)
            if scenario == "slow":
                await asyncio.sleep(1.2)
            if scenario == "inventory_error":
                failure_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                span.set_status(Status(StatusCode.ERROR, "insufficient stock"))
                log.error("inventory reservation rejected", extra={"scenario": scenario, "product_id": product_id})
                raise HTTPException(status_code=409, detail="insufficient stock")
            stock = await redis_client.hincrby("products", product_id, -1)
            if stock < 0:
                await redis_client.hset("products", product_id, 50)
            return {"reserved": True, "product_id": product_id, "remaining": max(stock, 0)}


if ROLE == "payment":
    @app.post("/charge")
    async def charge(payload: dict):
        scenario = payload["scenario"]
        with tracer.start_as_current_span("payment.authorize") as span:
            span.set_attribute("demo.scenario", scenario)
            span.set_attribute("payment.amount", payload["amount"])
            span.set_attribute("payment.currency", "USD")
            if scenario == "slow":
                await asyncio.sleep(1.8)
            if scenario == "timeout":
                await asyncio.sleep(4.0)
            if scenario == "payment_error":
                failure_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                span.set_status(Status(StatusCode.ERROR, "payment declined"))
                log.error("payment declined", extra={"scenario": scenario, "order_id": payload["order_id"]})
                raise HTTPException(status_code=503, detail="payment processor unavailable")
            return {"authorized": True, "authorization_id": f"auth-{uuid.uuid4().hex[:12]}"}


if ROLE == "orders":
    @app.post("/orders")
    async def persist_order(payload: dict):
        scenario = payload["scenario"]
        with tracer.start_as_current_span("orders.persist") as span:
            span.set_attribute("demo.scenario", scenario)

            def insert_order() -> None:
                with db_engine.begin() as connection:
                    if scenario == "db_error":
                        connection.execute(text("SELECT * FROM deliberately_missing_table"))
                    connection.execute(
                        text("INSERT INTO demo_orders (id, scenario, amount) VALUES (:id, :scenario, :amount)"),
                        {"id": payload["order_id"], "scenario": scenario, "amount": payload["amount"]},
                    )

            try:
                await asyncio.to_thread(insert_order)
                return {"stored": True, "order_id": payload["order_id"]}
            except Exception as exc:
                failure_count.add(1, {"service.role": ROLE, "demo.scenario": scenario})
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "database operation failed"))
                log.exception("database operation failed", extra={"scenario": scenario, "order_id": payload["order_id"]})
                raise HTTPException(status_code=503, detail="database operation failed") from exc


FastAPIInstrumentor.instrument_app(
    app,
    excluded_urls="healthz,readyz",
)
