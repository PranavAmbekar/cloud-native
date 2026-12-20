from fastapi.testclient import TestClient

from aipulse.main import app

client = TestClient(app)


def test_index_renders():
    r = client.get("/")
    assert r.status_code == 200
    assert "What is AI?" in r.text
    assert "GPU estimator" in r.text


def test_health_and_ready():
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200


def test_info():
    body = client.get("/api/v1/info").json()
    assert set(body) == {"version", "git_sha", "environment"}


def test_estimate_with_preset():
    r = client.post("/api/v1/compute/estimate", json={"model": "llama-3.1-8b", "gpu": "L4"})
    assert r.status_code == 200
    assert r.json()["gpu"] == "L4"


def test_estimate_custom_shape():
    r = client.post(
        "/api/v1/compute/estimate",
        json={"params_billion": 3, "layers": 28, "kv_heads": 8, "head_dim": 128},
    )
    assert r.status_code == 200


def test_estimate_unknown_preset():
    assert client.post("/api/v1/compute/estimate", json={"model": "nope"}).status_code == 404


def test_estimate_missing_shape():
    assert client.post("/api/v1/compute/estimate", json={}).status_code == 422


def test_estimate_bad_gpu():
    r = client.post("/api/v1/compute/estimate", json={"model": "mistral-7b", "gpu": "Z9"})
    assert r.status_code == 422


def test_metrics_exposed_and_counted():
    client.get("/api/v1/info")
    text = client.get("/metrics").text
    assert 'http_requests_total{method="GET",route="/api/v1/info",status="200"}' in text
    assert "aipulse_build_info" in text
