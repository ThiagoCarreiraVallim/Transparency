"""Router agregador da API (montado sob /api em app.main)."""

from fastapi import APIRouter

from app.api.routes import admin, agregados, consultas

api_router = APIRouter()
api_router.include_router(consultas.router)
api_router.include_router(agregados.router)
api_router.include_router(admin.router)
