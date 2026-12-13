from fastapi import APIRouter, Request

from schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/api/public-config", include_in_schema=False)
def public_config(request: Request) -> dict:
    """Browser sign-in settings. Publishable keys are public by design; secrets never appear here."""
    settings = request.app.state.settings
    if not settings.uses_supabase:
        return {"auth": None}
    return {"auth": {"supabase_url": settings.supabase_url.rstrip("/"),
                     "supabase_publishable_key": settings.supabase_publishable_key}}
