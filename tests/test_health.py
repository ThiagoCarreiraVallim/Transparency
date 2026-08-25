def test_health_returns_200_with_expected_fields(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) >= {"status", "database"}
    assert (body["status"] == "ok") == (body["database"] == "up")


def test_health_stays_200_when_database_is_down(client):
    """DATABASE_URL aponta para uma porta fechada (hermético em qualquer ambiente)."""
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "down"
    assert body["status"] == "degraded"


async def _fake_check_database() -> str:
    return "up"


def test_health_reports_up_when_database_responds(client, monkeypatch):
    monkeypatch.setattr("app.main.check_database", _fake_check_database)

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "up"
    assert body["status"] == "ok"
