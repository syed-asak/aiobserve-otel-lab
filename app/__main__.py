import os
import asyncio

import uvicorn


if __name__ == "__main__":
    if os.getenv("SERVICE_ROLE") == "load-generator":
        from app.loadgen import run

        asyncio.run(run())
    else:
        uvicorn.run(
            "app.main:app",
            host="0.0.0.0",
            port=int(os.getenv("PORT", "8080")),
            access_log=False,
        )
