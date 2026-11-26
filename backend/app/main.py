import secrets

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from .config import Settings, get_settings
from .routers import ai, applications, auth, extract, feed, gmail, review, stats, sync


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Job Tracker AI (demo)" if settings.demo_mode else "Job Tracker AI")

    if settings.demo_mode:
        _add_demo(app)

    @app.middleware("http")
    async def reject_foreign_origin(request: Request, call_next):
        """CSRF defence in depth: state-changing requests from a browser must come from the frontend origin."""
        origin = request.headers.get("origin")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin and origin != settings.frontend_url.rstrip("/"):
            return JSONResponse({"detail": "Forbidden origin"}, status_code=403)
        return await call_next(request)

    # Signed, HttpOnly session cookie. An unset SESSION_SECRET falls back to a random per-process key,
    # so sessions simply don't survive a restart (and login refuses to start without a real secret).
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret or secrets.token_urlsafe(32),
        session_cookie="jt_session",
        max_age=60 * 60 * 24 * 14,
        same_site="lax",
        https_only=settings.frontend_url.startswith("https://"),
    )

    # CORS limited to the frontend origin only (added last so it wraps everything, incl. error responses).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_url.rstrip("/")],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["*"],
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
    # These work on whatever get_client() returns: the real database, or the visitor's in-memory demo copy.
    app.include_router(applications.router)
    app.include_router(stats.router)
    app.include_router(review.router)
    app.include_router(feed.router)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "demo": settings.demo_mode}

    return app


def _add_demo(app: FastAPI) -> None:
    from .demo import sessions as ds

    app.state.demo_pool = ds.Pool()
    app.state.demo_limits = ds.Limiter()

    @app.middleware("http")
    async def demo_session(request: Request, call_next):
        """Pick the visitor's private copy, enforce per-visitor limits, and make get_client() return that copy."""
        if request.method == "OPTIONS" or request.url.path == "/health":
            return await call_next(request)
        pool, lim = app.state.demo_pool, app.state.demo_limits
        ip = ds.client_ip(request.headers, request.client.host if request.client else None)
        sid = ds.visitor_id(request.headers.get("x-demo-session"), ip)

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
        db = pool.get(sid)
        if request.method == "POST" and ds.RULES[0][2].match(request.url.path) and len(db.tables["applications"]) >= ds.MAX_APPLICATIONS:
            return JSONResponse({"detail": f"The demo holds at most {ds.MAX_APPLICATIONS} applications. Reset it to start over."},
                                status_code=422)
        request.state.demo_sid = sid
        token = ds.use_store(db)
        try:
            return await call_next(request)
        finally:
            ds.release(token)


app = create_app()
