from django.test import Client


def test_health_reports_process_status(client: Client) -> None:
    response = client.get("/health/")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_allows_head(client: Client) -> None:
    response = client.head("/health/")

    assert response.status_code == 200
    assert response.content == b""


def test_health_rejects_post(client: Client) -> None:
    assert client.post("/health/").status_code == 405
