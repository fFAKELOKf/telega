import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.staticfiles import StaticFiles
from telethon import errors

from .api import api
from .catalog_cache import CatalogCache
from .chats import Chats
from .config import Config
from .db import Database, Setting
from .files import DiskCache, MediaFiles
from .indexing import Indexer
from .local_analysis import Analyzer, PreviewIndexer
from .preview_queue import PreviewQueue
from .telegram import NETWORK, REVOKED, Telegram, explain

logger = logging.getLogger(__name__)
COOKIE = "tmb_local"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


def create_app(config: Config | None = None, telegram_factory=None) -> FastAPI:
    config = config or Config()
    token = secrets.token_urlsafe(32)
    remote_hosts = {
        h.strip().lower() for h in config.allowed_hosts.split(",") if h.strip()
    } - LOOPBACK
    allowed_hosts = LOOPBACK | remote_hosts

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config.prepare()
        db = Database(config.data_dir / "index.sqlite3")
        app.state.config = config
        app.state.db = db
        await db.migrate()
        app.state.catalog_cache = CatalogCache(db)
        async with db.sessions() as session:
            saved = await session.get(Setting, "cache")
        cache_mb = saved.value["cache_mb"] if saved else config.cache_mb
        app.state.cache = await asyncio.to_thread(
            DiskCache, config.data_dir, max(0, min(cache_mb, 8192)) * 1048576
        )
        telegram = (
            Telegram(config, db, telegram_factory) if telegram_factory else Telegram(config, db)
        )
        indexer = Indexer(db, telegram)
        telegram.bind_events = indexer.bind
        app.state.telegram = telegram
        app.state.indexer = indexer
        app.state.chats = Chats(db, telegram)
        app.state.files = MediaFiles(app.state.cache, db, telegram)
        await app.state.files.remove_orphaned_downloads()
        app.state.analyzer = Analyzer(db, app.state.files)
        app.state.previews = PreviewIndexer(db, app.state.files)
        app.state.preview_queue = PreviewQueue(db, indexer, app.state.previews)
        app.state.queue_actions = asyncio.Lock()

        async def restore():
            state = await telegram.status()
            if state["account"]:
                await indexer.restore(state["account"]["id"])
                await app.state.preview_queue.restore(state["account"]["id"])

        startup = asyncio.create_task(restore())
        try:
            yield
        finally:
            startup.cancel()
            await asyncio.gather(startup, return_exceptions=True)
            await app.state.preview_queue.stop()
            await indexer.stop()
            await telegram.disconnect()
            await db.engine.dispose()

    app = FastAPI(
        title="Telegram Media Browser",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def local_security(request: Request, call_next):
        raw_host = request.headers.get("host", "")
        try:
            host = urlsplit(f"//{raw_host}")
        except ValueError:
            return JSONResponse({"detail": "Недействительный Host."}, status_code=400)
        if (
            host.hostname not in allowed_hosts
            or host.username
            or host.password
            or host.path
            or host.query
            or host.fragment
        ):
            return JSONResponse({"detail": "Приложение доступно на localhost."}, status_code=400)
        if request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            fetch_site = request.headers.get("sec-fetch-site")
            expected_scheme = "https" if host.hostname in remote_hosts else request.url.scheme
            if (origin and origin.lower() != f"{expected_scheme}://{raw_host.lower()}") or (
                fetch_site and fetch_site not in {"same-origin", "none"}
            ):
                return JSONResponse({"detail": "Запрос с другого сайта отклонён."}, status_code=403)
            if request.url.path not in {"/api/local", "/api/health"}:
                candidate = request.cookies.get(COOKIE, "")
                if not candidate.isascii() or not secrets.compare_digest(candidate, token):
                    return JSONResponse({"detail": "Обновите локальную сессию."}, status_code=401)
                if (
                    request.method not in {"GET", "HEAD", "OPTIONS"}
                    and request.headers.get("x-tmb-request") != "1"
                ):
                    return JSONResponse({"detail": "Проверка CSRF не пройдена."}, status_code=403)
        try:
            response = await call_next(request)
        except Exception as error:
            if not request.url.path.startswith("/api/auth/"):
                raise
            logger.error("Unexpected Telegram authentication error (%s)", type(error).__name__)
            response = PlainTextResponse("Internal Server Error", status_code=500)
        response.headers["Content-Security-Policy"] = POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/local")
    async def local(request: Request):
        response = JSONResponse({"ok": True})
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="strict",
            path="/api",
            secure=request.url.hostname in remote_hosts,
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        detail = [
            {"field": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
            for item in error.errors()
        ]
        return JSONResponse(
            {"detail": "Проверьте значения полей.", "errors": detail}, status_code=422
        )

    async def upstream_error(request: Request, error: Exception):
        if isinstance(error, REVOKED):
            await app.state.preview_queue.stop()
            await app.state.indexer.stop()
            async with app.state.telegram.lock:
                await app.state.telegram.invalidate()
            app.state.catalog_cache.clear()
            status = 401
        elif isinstance(error, errors.FloodWaitError):
            return JSONResponse(
                {"detail": explain(error), "retry_after": error.seconds},
                status_code=429,
                headers={"Retry-After": str(error.seconds)},
            )
        elif isinstance(error, NETWORK):
            status = 503
        else:
            status = 400
        return JSONResponse({"detail": explain(error)}, status_code=status)

    for kind in (errors.RPCError, *REVOKED, *NETWORK):
        app.add_exception_handler(kind, upstream_error)

    app.include_router(api)
    if (config.static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=config.static_dir / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    async def frontend():
        index = config.static_dir / "index.html"
        if index.is_file():
            return FileResponse(index, media_type="text/html")
        return JSONResponse(
            {"detail": "Соберите frontend или запустите Vite."},
            status_code=503,
        )

    return app


app = create_app()
