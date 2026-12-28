from fastapi import FastAPI

from app.settings import settings

app = FastAPI(title="IslamMob backend")


@app.get("/health")
def health() -> dict[str, str]:
    """Is the server up, and which environment is it?"""
    return {"status": "ok", "environment": settings.environment}
