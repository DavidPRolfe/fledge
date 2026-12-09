from collections.abc import Mapping
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from fledge.control.store import Store
from fledge.control.web.internal_api import internal_routes
from fledge.control.web.pages import page_routes
from fledge.control.web.public_api import public_routes


def create_app(store: Store, triggers: Mapping[str, str]) -> FastAPI:
    app = FastAPI(title="fledge")
    app.include_router(public_routes(store))
    app.include_router(internal_routes(store))
    app.include_router(page_routes(store, triggers))
    app.mount(
        "/static", StaticFiles(directory=Path(__file__).parent / "static"), "static"
    )
    return app
