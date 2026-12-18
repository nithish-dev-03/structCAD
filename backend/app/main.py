from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logger = configure_logging(settings.DEBUG)
    warnings = settings.validate_startup_configuration()
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    settings.generated_path.mkdir(parents=True, exist_ok=True)
    logger.info(
        "Starting %s (env=%s, ai_model_configured=%s)",
        settings.APP_NAME,
        settings.APP_ENV,
        bool(settings.GOOGLE_API_KEY and settings.GOOGLE_MODEL),
    )
    for key, msg in warnings.items():
        logger.warning("Configuration notice (%s): %s", key, msg)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="AI-Powered Structural CAD Automation Platform API (v1)",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ValueError)
    async def value_error_handler(_: Request, exc: ValueError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(api_router, prefix="/api/v1")
    return app


app = create_app()
