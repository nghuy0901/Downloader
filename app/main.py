"""FastAPI entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings
from app.database import Database, VideoRepository
from app.library import Library


def create_app(settings: Settings | None = None) -> FastAPI:
    configured_settings = settings or Settings.from_env()
    library = Library(configured_settings.library_root)
    database = Database(configured_settings.metadata_dir / "library.db")
    repository = VideoRepository(database)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        library.ensure_structure()
        database.initialize()
        repository.recover_interrupted()
        yield

    app = FastAPI(lifespan=lifespan)
    app.state.settings = configured_settings
    app.state.library = library
    app.state.db = database
    app.state.repository = repository

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
