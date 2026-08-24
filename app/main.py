"""FastAPI entry point."""

from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings
from app.database import Database, VideoRepository
from app.jobs import DownloadManager
from app.library import Library


def create_app(
    settings: Settings | None = None,
    *,
    manager_factory: Callable[[VideoRepository, Library], DownloadManager] = DownloadManager,
) -> FastAPI:
    configured_settings = settings or Settings.from_env()
    library = Library(configured_settings.library_root)
    database = Database(library.metadata_dir / "library.db")
    repository = VideoRepository(database)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        library.ensure_structure()
        database.initialize()
        library.recover_attempt_placements(
            lambda record_id: (
                (record.status, record.file_path)
                if (record := repository.get_by_id(record_id)) is not None
                else (None, None)
            )
        )
        repository.recover_interrupted()
        library.clear_temp()
        manager = manager_factory(repository, library)
        app.state.manager = manager
        try:
            yield
        finally:
            manager.close()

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
