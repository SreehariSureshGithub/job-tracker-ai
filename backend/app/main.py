import secrets

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from .config import get_settings
from .routers import ai, applications, auth, extract, feed, gmail, review, stats, sync

settings = get_settings()
app = FastAPI(title="Job Tracker AI")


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
)

app.include_router(auth.router)
app.include_router(gmail.router)
app.include_router(applications.router)
app.include_router(stats.router)
app.include_router(sync.router)
app.include_router(ai.router)
app.include_router(review.router)
app.include_router(extract.router)
app.include_router(feed.router)


@app.get("/health")
def health() -> dict:
    return {"ok": True}
