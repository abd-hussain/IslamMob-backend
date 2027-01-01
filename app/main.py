import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import app_settings, auth, files, hijri, history, mushafs, ready, referrals
from app.guards import Guards
from app.limits import allow_more_open_files
from app.settings import settings

# uvicorn's request log holds the caller's IP address. We keep none, however the server is started.
logging.getLogger("uvicorn.access").disabled = True
# Also however it is started: many phones at once need more open files than a Mac gives by default.
allow_more_open_files()

# The /docs pages help while building. In production they would only help a stranger look around, and /docs
# loads its script from another company's server into a page where the admin's token is typed.
NO_DOCS = {"docs_url": None, "redoc_url": None, "openapi_url": None} if settings.on_host else {}

# No redirect for a last slash: its address is built from what the caller sent, and behind a proxy it can
# lead to plain http.
app = FastAPI(title="IslamMob backend", redirect_slashes=False, **NO_DOCS)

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
app.include_router(hijri.public)
app.include_router(hijri.admin)
app.include_router(referrals.public)
app.include_router(referrals.admin)
app.include_router(history.admin)


@app.get("/health")
def health() -> dict[str, str]:
    """Is the server up, and which environment is it?"""
    return {"status": "ok", "environment": settings.environment}


@app.get("/health/ready", responses={503: {"description": "Not ready"}})
def health_ready() -> dict[str, str]:
    """Can it do its work: database, its tables, the files folder? For the host's health check."""
    if problem := ready.problem():
        logging.getLogger("uvicorn.error").warning("Not ready: %s.", problem)
        raise HTTPException(503, "Not ready")
    return health()
