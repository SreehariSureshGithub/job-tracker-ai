# Job Tracker AI

Personal job-application tracker: reads Gmail, classifies recruiter replies (rules first, Gemini fallback),
updates application statuses in Supabase, and shows a dashboard. See [spec.md](spec.md) for the full spec.

> Work in progress: build step 1 (scaffold + Supabase connection).

## Layout
- `backend/` FastAPI (Python 3.11+)
- `frontend/` Next.js (App Router) + TypeScript + Tailwind
- `supabase/migrations/` schema changes (new files only, never edit applied ones)
- `prompts/` versioned Gemini prompts

## Run locally

Backend:
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
cp .env.example .env              # then fill SUPABASE_URL and SUPABASE_SECRET_KEY
# Until Google login exists (build step 4), set AUTH_DISABLED=true in .env (localhost only)
uvicorn app.main:app --reload --port 8000
pytest
```

Frontend:
```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev                       # http://localhost:3000
```

Never commit `.env*` files other than `.env.example`.
