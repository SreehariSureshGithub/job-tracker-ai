import secrets
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from . import logs
from .config import Settings, get_settings
from .ratelimit import Limiter, client_ip
from .routers import account, ai, applications, auth, extract, feed, gmail, people, review, stats, sync, welcome

SESSION_DAYS = 30  # the cookie's lifetime; the server-side record also ends after 30 days (see auth_sessions)
BODY_LIMIT = 64_000  # bytes per request body
BODY_LIMITS = {"/extract-job": 256_000}  # pasted job text may be up to 50,000 characters
AUTH_LIMIT = ("auth", 20, 60)  # sign-in attempts per address per minute
READY_LIMIT = ("ready", 60, 60)  # readiness checks per address per minute (the wake-up screen polls every 2 s)
READY_TIMEOUT = 5.0  # seconds the database gets to answer the readiness check
_ready_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ready")


def _database_answers() -> bool:
    """One tiny query (one row of users, with the newest column: a database without its last step is not ready).
    False on any error or after READY_TIMEOUT; never raises."""
    from .db import system_client

    def probe() -> None:
        system_client().table("users").select("id,welcomed_at").limit(1).execute()

    try:
        _ready_pool.submit(probe).result(timeout=READY_TIMEOUT)
        return True
    except FutureTimeout:
        logs.log.warning("readiness check: the database did not answer within %ss", READY_TIMEOUT)
        return False
    except Exception as e:  # noqa: BLE001 - only the type and location are logged, nothing is returned
        logs.failure("readiness check", e)
        return False
_STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


class BodySizeLimit:
    """Refuse request bodies over the limit with 413, whether or not they declare a Content-Length."""

    def __init__(self, app, default: int = BODY_LIMIT, per_path: dict[str, int] | None = None):
        self.app, self.default, self.per_path = app, default, per_path or {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in _STATE_CHANGING:
            return await self.app(scope, receive, send)
        limit = self.per_path.get(scope["path"].rstrip("/"), self.default)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            return await self._too_large(scope, receive, send, limit)
        body, more = b"", True
        while more:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body += msg.get("body", b"")
            if len(body) > limit:
                return await self._too_large(scope, receive, send, limit)
            more = msg.get("more_body", False)
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)

    @staticmethod
    async def _too_large(scope, receive, send, limit):
        await JSONResponse({"detail": f"Request too large (limit {limit // 1000} KB)."}, status_code=413)(scope, receive, send)


def _security_headers(settings: Settings) -> dict[str, str]:
    h = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",  # JSON only: nothing may load or frame it
        # Personal data: never stored by a browser or a CDN (the Vercel rewrite honours upstream cache headers).
        "Cache-Control": "no-store",
    }
    if not settings.is_local():
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return h


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logs.setup()
    local = settings.is_local()
    # The interactive API docs list every endpoint: only on a developer's machine.
    app = FastAPI(
        title="ApplTrack (demo)" if settings.demo_mode else "ApplTrack",
        docs_url="/docs" if local else None,
        redoc_url=None,
        openapi_url="/openapi.json" if local else None,
    )
    frontend = settings.frontend_url.rstrip("/")

    # Middleware runs outermost-last-added. Innermost first: turn any unexpected error into a JSON 500 with an error
    # id (logged without personal data). Being inside CORS, the browser can read it instead of seeing "Failed to fetch".
    @app.middleware("http")
    async def json_errors(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as e:  # noqa: BLE001
            eid = logs.failure(f"{request.method} {logs.safe_path(request.url.path)}", e)
            return JSONResponse({"detail": f"Something went wrong on the server (error {eid}).", "error_id": eid}, status_code=500)

    @app.exception_handler(RequestValidationError)
    async def without_what_was_sent(_request: Request, e: RequestValidationError):
        """FastAPI's own answer repeats the input, and the input can be a key."""
        said = [{"type": err["type"], "msg": err["msg"],  # an unknown field is named by whoever sent it
                 "loc": list(err["loc"][:-1] if err["type"] == "extra_forbidden" else err["loc"])} for err in e.errors()]
        return JSONResponse({"detail": said}, status_code=422)

    if settings.demo_mode:
        _add_demo(app)
    else:
        app.state.auth_limits = Limiter()

        @app.middleware("http")
        async def limit_sign_in(request: Request, call_next):
            path = request.url.path
            sign_in = path in ("/auth/login", "/auth/connect-gmail", "/auth/connect-sending", "/auth/callback")
            rule = AUTH_LIMIT if sign_in else READY_LIMIT if path == "/health/ready" else None
            if rule:
                ip = client_ip(request.headers, request.client.host if request.client else None)
                if (wait := app.state.auth_limits.allow(ip, *rule)) is not None:
                    message = "Too many sign-in attempts. Try again in a minute." if rule is AUTH_LIMIT else "Too many requests."
                    return JSONResponse({"detail": message}, status_code=429, headers={"Retry-After": str(int(wait) + 1)})
            return await call_next(request)

    @app.middleware("http")
    async def require_own_origin(request: Request, call_next):
        """CSRF defence in depth: a state-changing request must say it comes from the frontend origin. Browsers always
        send Origin on these requests; one without it is not from our page."""
        if request.method in _STATE_CHANGING:
            origin = request.headers.get("origin")
            if origin != frontend:
                return JSONResponse({"detail": "Forbidden origin" if origin else "Missing Origin header"}, status_code=403)
        return await call_next(request)

    # Signed, HttpOnly cookie holding only random ids (see auth_sessions). An unset SESSION_SECRET is only possible
    # on localhost (config refuses it elsewhere): then a random per-process key is used and sessions end on restart.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret or secrets.token_urlsafe(32),
        session_cookie="jt_session",
        max_age=60 * 60 * 24 * SESSION_DAYS,
        same_site="lax",
        https_only=settings.frontend_url.startswith("https://"),
    )
    app.add_middleware(BodySizeLimit, default=BODY_LIMIT, per_path=BODY_LIMITS)

    headers = _security_headers(settings)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in headers.items():
            if k == "Content-Security-Policy" and request.url.path in ("/docs", "/openapi.json"):
                continue  # the local docs page loads its own scripts
            response.headers.setdefault(k, v)
        return response

    # CORS limited to the frontend origin only (added last so it wraps everything, incl. the JSON errors above).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[frontend],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Content-Type", "X-Demo-Session", "X-ApplTrack-User"],
        expose_headers=["Retry-After"],
    )

    if settings.demo_mode:
        from .demo.router import router as demo_router

        # Demo replacements for sign-in, Gmail, sync, AI usage and link extraction; the real versions are not mounted.
        app.include_router(demo_router)
    else:
        app.include_router(auth.router)
        app.include_router(gmail.router)
        app.include_router(sync.router)
        app.include_router(ai.router)
        app.include_router(extract.router)
        app.include_router(people.router)
        app.include_router(welcome.router)
        app.include_router(account.router)
        app.include_router(review.answers)
    # These work on whatever user_db() returns: one person's view of the database, or the visitor's in-memory demo copy.
    app.include_router(applications.router)
    app.include_router(stats.router)
    app.include_router(review.router)
    app.include_router(feed.router)

    @app.get("/health")
    def health() -> dict:
        """Liveness, for Render's health check and the wake-up screen: answers without touching the database."""
        return {"ok": True, "demo": settings.demo_mode}

    @app.get("/health/ready")
    def ready(response: Response) -> dict:
        """Readiness, for the wake-up screen: can the app reach its data? Only {ok, db}; never data or error text.
        The real app runs one tiny query; the demo checks that its in-memory seed is built."""
        db = app.state.demo_pool.warm() if settings.demo_mode else _database_answers()
        if not db:
            response.status_code = 503
        return {"ok": db, "db": db}

    return app


def _add_demo(app: FastAPI) -> None:
    from .demo import sessions as ds

    app.state.demo_pool = ds.Pool()
    app.state.demo_limits = ds.Limiter()

    @app.middleware("http")
    async def demo_session(request: Request, call_next):
        """Pick the visitor's private copy, enforce per-visitor limits, and make user_db() return that copy."""
        if request.method == "OPTIONS" or request.url.path in ("/health", "/health/ready"):
            return await call_next(request)
        pool, lim = app.state.demo_pool, app.state.demo_limits
        ip = ds.client_ip(request.headers, request.client.host if request.client else None)
        sid = ds.visitor_id(request.headers.get("x-demo-session"))
        if sid is None:
            if request.method == "GET" and request.url.path == "/auth/login":  # a plain link, not an API call
                return await call_next(request)
            return JSONResponse({"detail": "Missing or invalid X-Demo-Session header."}, status_code=400)

        def too_many(wait: float, what: str) -> JSONResponse:
            return JSONResponse({"detail": f"Demo limit reached ({what}). Try again in {int(wait // 60) + 1} min."},
                                status_code=429, headers={"Retry-After": str(int(wait) + 1)})

        for key, (rule, limit, window) in ((ip, ds.PER_IP), (sid, ds.ALL_REQUESTS)):
            if (wait := lim.allow(key, rule, limit, window)) is not None:
                return too_many(wait, "too many requests")
        if not pool.exists(sid) and (wait := lim.allow(ip, *ds.NEW_SESSIONS_PER_IP)) is not None:
            return too_many(wait, "too many new demo sessions")
        for rule, method, pattern, limit, window in ds.RULES:
            if request.method == method and pattern.match(request.url.path):
                if (wait := lim.allow(sid, rule, limit, window)) is not None:
                    return too_many(wait, rule)
        try:
            db = pool.get(sid)
        except ds.PoolFull:
            return JSONResponse({"detail": "The demo is busy right now. Try again in a few minutes."}, status_code=503,
                                headers={"Retry-After": "300"})
        if request.method == "POST" and ds.RULES[0][2].match(request.url.path) and len(db.tables["applications"]) >= ds.MAX_APPLICATIONS:
            return JSONResponse({"detail": f"The demo holds at most {ds.MAX_APPLICATIONS} applications. Reset it to start over."},
                                status_code=422)
        request.state.demo_sid = sid
        request.state.demo_db = db
        token = ds.use_store(db)
        try:
            return await call_next(request)
        finally:
            ds.release(token)


app = create_app()
