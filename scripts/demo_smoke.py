from contextlib import contextmanager
from threading import Thread
from time import monotonic, sleep

import uvicorn

from app.config import DEMO_BASE_URL
from demo_site.routes import origin


@contextmanager
def demo_server(listener=None):
    from app.main import app

    _, host, port = origin(DEMO_BASE_URL)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    sockets = [listener] if listener else None
    thread = Thread(target=server.run, kwargs={"sockets": sockets}, daemon=True)
    thread.start()
    try:
        deadline = monotonic() + 10
        while not server.started and thread.is_alive() and monotonic() < deadline:
            sleep(.05)
        if not server.started:
            raise RuntimeError("Could not start the local demo server.")
        yield DEMO_BASE_URL
    finally:
        server.should_exit = True
        thread.join(timeout=15)
