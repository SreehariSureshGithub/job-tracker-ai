from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .routers import applications, stats

app = FastAPI(title="Job Tracker AI")

# CORS limited to the frontend origin only.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_url],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["*"],
)

app.include_router(applications.router)
app.include_router(stats.router)


@app.get("/health")
def health() -> dict:
    return {"ok": True}
