"""Global daily collection settings API contract, isolated from real accounts."""
from fastapi.testclient import TestClient
from app import main
from app.radar import RadarStore


def test_settings_api_persists_time_and_rejects_invalid_values(tmp_path, monkeypatch):
    store = RadarStore(tmp_path)
    monkeypatch.setattr(main, "radar_store", store)
    client = TestClient(main.app)
    response = client.put("/api/radar/settings", json={"collectDailyTime": "22:47", "collectEnabled": False})
    assert response.status_code == 200
    assert client.get("/api/radar/settings").json()["settings"]["collectDailyTime"] == "22:47"
    for value in ["", "24:00", "12:60", "9:00", None]:
        assert client.put("/api/radar/settings", json={"collectDailyTime": value}).status_code == 422
    assert store.get_settings()["collectDailyTime"] == "22:47"
    assert client.put("/api/radar/settings", json={"collectEnabled": True}).status_code == 200
    assert store.get_settings()["collectDailyTime"] == "22:47"
