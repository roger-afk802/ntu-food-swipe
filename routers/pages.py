"""Public legal pages, readable without signing in."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"
router = APIRouter(include_in_schema=False)


@router.get("/privacy")
def privacy() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "privacy.html", media_type="text/html; charset=utf-8")


@router.get("/terms")
def terms() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "terms.html", media_type="text/html; charset=utf-8")
