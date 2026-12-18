from fastapi import APIRouter

from app.api.v1 import auth, cad, documents, health, processing, projects

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(projects.router)
api_router.include_router(documents.router)
api_router.include_router(processing.router)
api_router.include_router(cad.router)
