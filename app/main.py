"""FastAPI entry point."""

from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import install_routes
from app.config import Settings
from app.database import Database, VideoRepository
from app.jobs import DownloadManager
from app.library import Library, LibraryInitializationError, LibraryPathError


STATIC_DIR = Path(__file__).with_name("static")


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
        def tracked_owners_for(path: Path) -> set[int]:
            owners: set[int] = set()
            for record in repository.list_file_owners():
                if record.id is None or record.file_path is None:
                    continue
                try:
                    tracked = library.resolve_relative_path(Path(record.file_path))
                except LibraryPathError as error:
                    raise LibraryInitializationError(
                        f"Tracked path for video {record.id} is invalid: {error}"
                    ) from error
                if library.managed_paths_match(tracked, path):
                    owners.add(record.id)
            return owners

        library.recover_orphan_reservations(tracked_owners_for)
        library.recover_attempt_placements(
            lambda record_id: (
                (record.status, record.file_path)
                if (record := repository.get_by_id(record_id)) is not None
                else (None, None)
            ),
            tracked_owners_for,
        )
        library.recover_move_journals(
            lambda record_id: (
                (record.status, record.file_path)
                if (record := repository.get_by_id(record_id)) is not None
                else (None, None)
            ),
            tracked_owners_for,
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
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )
    app.state.settings = configured_settings
    app.state.library = library
    app.state.db = database
    app.state.repository = repository

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    install_routes(app, configured_settings, library, repository)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


app = create_app()
