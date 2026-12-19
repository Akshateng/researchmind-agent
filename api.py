"""FastAPI service for the ResearchMind scholarly research pipeline."""

from __future__ import annotations

import asyncio
from groq import APIError, RateLimitError
from collections import deque
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import field_validator
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from auth import (
    initialize_auth_store,
    login,
    research_history,
    revoke_token,
    save_research,
    saved_report,
    save_feedback,
    signup,
    user_for_token,
)
from pipeline import run_research_pipeline, review_report

app = FastAPI(title="ResearchMind API", version="1.0.0")
initialize_auth_store()

# Vite serves the React client locally during development. Restrict this list in production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)


# One Uvicorn worker per instance. Keep public provider use bounded.
recent = {"auth": deque(), "research": deque()}
active = 0
provider_queue = asyncio.Lock()


async def queued_call(function, *args):
    # FIFO on the single Uvicorn loop. Never block login or health requests.
    try:
        await asyncio.wait_for(provider_queue.acquire(), timeout=75)
    except TimeoutError as exc:
        raise HTTPException(429, "Research queue full. Please try again in a minute.",
                            headers={"Retry-After": "60"}) from exc
    try:
        return await run_in_threadpool(function, *args)
    finally:
        provider_queue.release()



@app.middleware("http")
async def limit_usage(request: Request, call_next):
    global active
    path = request.url.path.rstrip("/")
    research_call = request.method == "POST" and path in {"/api/research", "/api/review"}
    if research_call or (request.method == "POST" and path in {"/api/auth/login", "/api/auth/signup"}):
        now = monotonic()
        queue = recent["research" if research_call else "auth"]
        while queue and queue[0] <= now - 60:
            queue.popleft()
        if len(queue) >= (6 if research_call else 30) or (research_call and active >= 3):
            return JSONResponse({"detail": "Server busy. Please try again in a minute."}, 429, headers={"Retry-After": "60"})
        queue.append(now)
    if research_call:
        active += 1
    try:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        if research_call:
            active -= 1


class ResearchRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=500, description="Topic to research")
    max_papers: int = Field(default=10, ge=5, le=30)


    @field_validator("topic", mode="before")
    @classmethod
    def clean_topic(cls, value):
        return value.strip() if isinstance(value, str) else value


class Paper(BaseModel):
    title: str
    authors: list[str]
    year: int | None
    venue: str
    url: str
    doi: str | None
    abstract: str
    citation_count: int
    source: str


class ResearchResponse(BaseModel):
    topic: str
    papers: list[Paper]
    report: str
    feedback: str
    history_id: int | None = None


class SignUpRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=256)


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return authorization.removeprefix("Bearer ").strip() or None


@app.post("/api/auth/signup")
def create_account(request: SignUpRequest) -> dict:
    try:
        return signup(request.name, request.email, request.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/auth/login")
def sign_in(request: LoginRequest) -> dict:
    try:
        return login(request.email, request.password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@app.get("/api/auth/me")
def current_account(authorization: str | None = Header(default=None)) -> dict:
    user = user_for_token(_bearer_token(authorization))
    if not user:
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    return {"user": user}


@app.post("/api/auth/logout")
def sign_out(authorization: str | None = Header(default=None)) -> dict[str, bool]:
    revoke_token(_bearer_token(authorization))
    return {"ok": True}


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/history")
def get_research_history(authorization: str | None = Header(default=None)) -> dict:
    user = user_for_token(_bearer_token(authorization))
    if not user:
        raise HTTPException(status_code=401, detail="Please log in to view your saved research.")
    return {"items": research_history(int(user["id"]))}


@app.post("/api/research", response_model=ResearchResponse)
async def research(request: ResearchRequest, authorization: str | None = Header(default=None)) -> dict:
    """Run synchronous LLM and scholarly-index work without blocking the API loop."""
    user = user_for_token(_bearer_token(authorization))
    if authorization and not user:
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    try:
        result = await queued_call(
            run_research_pipeline, request.topic, request.max_papers
        )
        response = {
            "topic": result["topic"],
            "papers": result["papers"],
            "report": result["report"],
            "feedback": result["feedback"],
        }
        if user:
            response["history_id"] = save_research(int(user["id"]), response)
        return response
    except HTTPException:
        raise
    except RateLimitError as exc:
        raise HTTPException(status_code=429, detail="AI quota reached. Please try again later.") from exc
    except Exception as exc:
        # Do not return provider/API-key details to the browser.
        raise HTTPException(
            status_code=502,
            detail="The research service could not complete the request. Please try again later.",
        ) from exc


class SavedReview(BaseModel):
    history_id: int = Field(gt=0, le=2**63-1)


class SourceExcerpt(BaseModel):
    title: str = Field(max_length=500)
    year: int | None
    abstract: str = Field(max_length=1600)


class GuestReview(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    report: str = Field(min_length=1, max_length=32000)
    papers: list[SourceExcerpt] = Field(min_length=1, max_length=30)


@app.post("/api/review")
async def retry_review(request: SavedReview | GuestReview,
                       authorization: str | None = Header(default=None)):
    if isinstance(request, SavedReview):
        user = user_for_token(_bearer_token(authorization))
        if not user:
            raise HTTPException(401, "Sign in again to review this report.")
        user_id = int(user["id"])
        item = saved_report(user_id, request.history_id)
        if not item:
            raise HTTPException(404, "Saved report not found.")
        if not item["papers"] or not item["feedback"].startswith("The AI review "):
            return {"feedback": item["feedback"]}
    else:
        item = request.model_dump()
    try:
        feedback = await queued_call(review_report, item["topic"], item["papers"], item["report"])
    except RateLimitError as exc:
        raise HTTPException(429, "AI usage limit reached. Please retry later.") from exc
    except APIError as exc:
        raise HTTPException(503, "Review unavailable. Your report is still saved.") from exc
    if not feedback.strip():
        raise HTTPException(503, "No feedback returned. Please retry later.")
    if isinstance(request, SavedReview):
        save_feedback(user_id, request.history_id, feedback)
    return {"feedback": feedback}


dist = Path(__file__).resolve().parent / "frontend" / "dist"
if (dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
