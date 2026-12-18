import sys
from types import SimpleNamespace

import agent


def test_cleanup_does_not_import_renderer(monkeypatch):
    monkeypatch.delitem(sys.modules, "nlc.core.skin_renderer", raising=False)
    assert agent.handle_release_renderer({}) == {"ok": True}
    assert "nlc.core.skin_renderer" not in sys.modules


def test_renderer_budget_and_inflight_cleanup(monkeypatch):
    from nlc.core import skin_renderer as module

    renderer = module.SkinRenderer3D
    monkeypatch.setattr(renderer, "_cached_renderers", {})
    monkeypatch.setattr(module, "Model3DRenderer", lambda *args: object())
    for i in range(20):
        current = renderer.get_renderer(str(i))
        assert renderer.get_renderer(str(i)) is current
        assert len(renderer._cached_renderers) <= 2

    def build(*args):
        agent.handle_release_renderer({})
        return SimpleNamespace(ready=True)

    monkeypatch.setattr(module, "Model3DRenderer", build)
    assert renderer.get_renderer("pending").ready
    assert not renderer._cached_renderers
