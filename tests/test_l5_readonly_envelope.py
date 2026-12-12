"""The polymarket_l5 package is stdlib-only, GET-only, allowlisted and auth-free."""
import ast
import pathlib
import sys

import pytest

from src.polymarket_l5 import config, http_client

PKG = pathlib.Path(__file__).resolve().parents[1] / "src" / "polymarket_l5"


def _imports(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name.split(".")[0], 0
        elif isinstance(node, ast.ImportFrom):
            yield (node.module or "").split(".")[0], node.level


def test_stdlib_only():
    for path in PKG.glob("*.py"):
        for name, level in _imports(path):
            if level or name == "__future__":
                continue
            assert name in sys.stdlib_module_names, f"{path.name} imports {name}"


def test_no_auth_headers_or_mutating_methods():
    """No string literal in code names an auth header or a non-GET method.

    Docstrings are skipped (they describe the envelope); only literals count.
    """
    banned = {"authorization", "x-api-key", "api-key", "cookie", "poly_signature",
              "poly_api_key", "post", "put", "patch", "delete"}
    for path in PKG.glob("*.py"):
        tree = ast.parse(path.read_text())
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))
                      and n.body and isinstance(n.body[0], ast.Expr)
                      and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and id(node) not in docstrings:
                assert node.value.strip().lower() not in banned, f"{path.name}: {node.value!r}"
        assert "method=" not in path.read_text().replace('method="GET"', ""), path.name


def test_host_allowlist_enforced_before_any_request():
    assert config.ALLOWED_HOSTS
    called = []
    for url in ("https://evil.example.com/x", "http://" + sorted(config.ALLOWED_HOSTS)[0] + "/x"):
        with pytest.raises(http_client.DisallowedRequest):
            http_client.get_json(url, opener=lambda u, t: called.append(u))
    assert not called


def test_request_is_get_without_auth(monkeypatch):
    seen = []

    class Resp:
        status = 200
        def read(self):
            return b"[]"
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_urlopen(request, timeout):
        seen.append(request)
        return Resp()

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen)
    host = sorted(config.ALLOWED_HOSTS)[0]
    status, payload, _ = http_client.get_json(f"https://{host}/x", attempts=1)
    assert status == 200 and payload == []
    (req,) = seen
    assert req.get_method() == "GET"
    assert not any(k.lower() in ("authorization", "cookie") for k in req.headers)
