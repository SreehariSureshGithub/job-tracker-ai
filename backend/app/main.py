from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .auth import require_user
from .config import get_settings
from .db import get_client

app = FastAPI(title="Job Tracker AI")

# CORS limited to the frontend origin only.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_url],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/applications")
def list_applications(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _user: str = Depends(require_user),
) -> dict:
    """Read-only listing (step 1). Filters/search/pagination arrive in step 2."""
    try:
        res = (
            get_client()
            .table("applications")
            .select("*", count="exact")
            .order("app_code")
            .range(offset, offset + limit - 1)
            .execute()
        )
    except RuntimeError as e:  # missing env vars
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"total": res.count, "items": res.data}
