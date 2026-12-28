import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import app_settings, auth, files, mushafs
from app.guards import Guards
from app.settings import settings

# uvicorn's request log holds the caller's IP address. We keep none, however the server is started.
logging.getLogger("uvicorn.access").disabled = True

app = FastAPI(title="IslamMob backend")

# The one added last is outside, so the panel can also read what Guards refuses.
app.add_middleware(Guards)
# Only for browsers (the admin panel). The phone app is not affected.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.admin_origin_list,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def wrong_fields(request: Request, error: RequestValidationError) -> JSONResponse:
    """Says which fields are wrong, without sending back what was typed (it can hold a password)."""
    detail = [{key: wrong[key] for key in ("type", "loc", "msg")} for wrong in error.errors()]
    return JSONResponse({"detail": detail}, status_code=422)


app.include_router(app_settings.public)
app.include_router(auth.router)
app.include_router(app_settings.admin)
app.include_router(mushafs.public)
app.include_router(mushafs.admin)
app.include_router(files.public)
app.include_router(files.admin)


@app.get("/health")
def health() -> dict[str, str]:
    """Is the server up, and which environment is it?"""
    return {"status": "ok", "environment": settings.environment}
