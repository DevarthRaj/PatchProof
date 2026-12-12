import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from importlib.metadata import version

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import REPLAY, ROOT
from app.db import initialize
from app.tickets import TicketActionError, claim_recheck, due_tickets
from app.workflow import run_recheck
from demo_site.routes import router as demo_router
from app.web import router as web_router


async def watch(executor):
    while True:
        await asyncio.sleep(5)
        for identifier in due_tickets():
            try:
                claim_recheck(identifier)
            except TicketActionError:
                continue
            executor.submit(run_recheck, identifier)


@asynccontextmanager
async def lifespan(app):
    initialize()
    print(f"Playwright {version('playwright')}", flush=True)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="patchproof") as executor:
        app.state.executor = executor
        watcher = None if REPLAY else asyncio.create_task(watch(executor))
        try:
            yield
        finally:
            if watcher:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher


app = FastAPI(title="PatchProof", lifespan=lifespan)
app.include_router(demo_router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/health")
def health():
    return {"status": "ok", "playwright": version("playwright")}
