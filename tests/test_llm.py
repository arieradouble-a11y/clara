import pytest

from clara.llm import MockProvider, get_check_provider, get_provider


def test_default_provider_is_mock(monkeypatch):
    monkeypatch.delenv("CLARA_PROVIDER", raising=False)
    assert isinstance(get_provider(), MockProvider)


def test_unknown_provider_raises():
    with pytest.raises(ValueError, match="Unknown provider"):
        get_provider("nope")


def test_check_provider_falls_back_to_default(monkeypatch):
    # No CLARA_CHECK_PROVIDER set -> same default as the simplifier (mock).
    monkeypatch.delenv("CLARA_CHECK_PROVIDER", raising=False)
    monkeypatch.delenv("CLARA_PROVIDER", raising=False)
    assert isinstance(get_check_provider(), MockProvider)


def test_check_provider_prefers_its_own_env(monkeypatch):
    # An independent grader is configured; the simplifier stays on mock.
    monkeypatch.setenv("CLARA_PROVIDER", "mock")
    monkeypatch.setenv("CLARA_CHECK_PROVIDER", "ollama")
    checker = get_check_provider()
    assert checker.__class__.__name__ == "OllamaProvider"  # not the mock simplifier


def test_check_provider_explicit_name_wins(monkeypatch):
    monkeypatch.setenv("CLARA_CHECK_PROVIDER", "ollama")
    # An explicit argument overrides the env.
    assert get_check_provider("mock").__class__.__name__ == "MockProvider"


def test_post_json_retries_on_429_and_succeeds(monkeypatch):
    import httpx

    from clara.llm import base as llm_base

    calls = {"n": 0}

    class _FakeResp:
        def __init__(self, status_code, data=None, headers=None):
            self.status_code = status_code
            self._data = data or {}
            self.headers = headers or {}

        def raise_for_status(self):
            if self.status_code >= 400:
                req = httpx.Request("POST", "https://example.test")
                raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self.status_code, request=req))

        def json(self):
            return self._data

    class _FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return _FakeResp(429, headers={"Retry-After": "0"})
            return _FakeResp(200, data={"ok": True})

    monkeypatch.setattr(llm_base, "_http_client", lambda: _FakeClient())
    monkeypatch.setattr(llm_base.time, "sleep", lambda _s: None)
    assert llm_base._post_json("https://example.test", payload={}, retries=2) == {"ok": True}
    assert calls["n"] == 2


def test_post_json_does_not_retry_400(monkeypatch):
    import httpx

    from clara.llm import base as llm_base

    calls = {"n": 0}

    class _FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            req = httpx.Request("POST", url)
            return httpx.Response(400, request=req)

    monkeypatch.setattr(llm_base, "_http_client", lambda: _FakeClient())
    with pytest.raises(httpx.HTTPStatusError):
        llm_base._post_json("https://example.test", payload={}, retries=2)
    assert calls["n"] == 1
