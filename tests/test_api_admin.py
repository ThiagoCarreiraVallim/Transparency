"""Testes [INTEGRATION] das rotas administrativas protegidas por X-Admin-Key."""

import pytest

from app.core.config import get_settings

pytestmark = pytest.mark.integration

ADMIN_KEY = "segredo-teste"


@pytest.fixture
def api_with_key(api_integration, monkeypatch):
    """Cliente com admin_api_key configurada (restaurada após o teste)."""
    monkeypatch.setattr(get_settings(), "admin_api_key", ADMIN_KEY)
    return api_integration


def test_403_without_header(api_with_key):
    resp = api_with_key.post("/api/admin/consolidar")
    assert resp.status_code == 403


def test_403_wrong_header(api_with_key):
    resp = api_with_key.post("/api/admin/consolidar", headers={"X-Admin-Key": "errada"})
    assert resp.status_code == 403


def test_consolidate_200_with_metrics(api_with_key):
    """Consolidar real é idempotente: roda contra o Postgres de integração."""
    resp = api_with_key.post("/api/admin/consolidar", headers={"X-Admin-Key": ADMIN_KEY})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"orgaos_novos", "fatos_inseridos", "fatos_atualizados"}
    for value in body.values():
        assert isinstance(value, int) and value >= 0


def test_refresh_views_200_lista_views(api_with_key):
    resp = api_with_key.post("/api/admin/refresh-views", headers={"X-Admin-Key": ADMIN_KEY})
    assert resp.status_code == 200
    assert resp.json() == {
        "views_atualizadas": [
            "mv_gasto_mensal",
            "mv_total_mensal",
            "mv_gasto_categoria",
            "mv_gasto_orgao",
        ]
    }
