

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response

import uvicorn

from server.config import HOST, PORT, TEMPLATES_DIR
from server.routes.web import web_router
from server.routes.internal_api import internal_api_router
from server.routes.public_api import public_api_router
from server.routes.websocket_api import websocket_api_router

# Loyverse automatic receipt printing
from server.loyverse_webhook import loyverse_router

import server.db as db


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize database
    db.init_db()
    db.cleanup_temporary_jobs(older_than_seconds=300)

    # Periodic background job cleaner
    async def periodic_cleaner():
        while True:
            try:
                await asyncio.sleep(60)
                db.cleanup_temporary_jobs(
                    older_than_seconds=300
                )
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    cleaner_task = asyncio.create_task(periodic_cleaner())

    yield

    cleaner_task.cancel()


# Create FastAPI application
app = FastAPI(
    title="TinyPOS Thermal Printer Bridge",
    description=(
        "FastAPI bridge to stream invoices and receipts "
        "to Bainiu / Tiny Print BLE thermal printers."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Static files
STATIC_DIR = TEMPLATES_DIR / "static"

if STATIC_DIR.exists():
    app.mount(
        "/static",
        StaticFiles(directory=str(STATIC_DIR)),
        name="static",
    )


# Favicon
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    fav_ico = STATIC_DIR / "favicon.ico"

    if fav_ico.exists():
        return FileResponse(
            fav_ico,
            media_type="image/x-icon",
        )

    fav_png = STATIC_DIR / "icon.png"

    if fav_png.exists():
        return FileResponse(
            fav_png,
            media_type="image/png",
        )

    return Response(status_code=404)


# Register existing routes
app.include_router(web_router)
app.include_router(internal_api_router)
app.include_router(public_api_router)
app.include_router(websocket_api_router)

# Register Loyverse webhook route
app.include_router(loyverse_router)


if __name__ == "__main__":
    print(f"Starting TinyPOS on http://{HOST}:{PORT}")

    uvicorn.run(
        "main:app",
        host=HOST,
        port=PORT,
        reload=False,
        proxy_headers=True,
    )
