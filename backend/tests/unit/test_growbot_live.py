"""The growbot.dev layer (growbot/patches/live.py) and the fence strip in apply.py, loaded by
path: the committed live files are the pinned bytes, a lay refuses anything off its pin, and a
refresh never reads a page that is not the file (GROWBOT_UPSTREAM_CATCHUP_PLAN.md U1)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_PATCHES = Path(__file__).resolve().parents[3] / "growbot" / "patches"


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, _PATCHES / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


live = _load("growbot_live", "live.py")
apply = _load("growbot_apply_live", "apply.py")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_the_committed_live_files_are_the_pinned_bytes() -> None:
    pin = json.loads((_PATCHES / "upstream.json").read_text())
    files = pin["live"]["files"]
    assert files and pin["live"]["base"] == "https://growbot.dev"
    for entry in files:
        assert _sha((_PATCHES / "live" / entry["path"]).read_bytes()) == entry["sha256"]
    committed = {
        p.relative_to(_PATCHES / "live").as_posix() for p in (_PATCHES / "live").rglob("*")
    }
    assert {e["path"] for e in files} == {p for p in committed if (_PATCHES / "live" / p).is_file()}
    # Nothing the build excludes or never takes is pinned.
    assert not {e["path"] for e in files} & (set(apply.EXCLUDED) | live.NOT_TAKEN)


@pytest.fixture
def layer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    up = tmp_path / "upstream"
    (up / "app" / "v3").mkdir(parents=True)
    (up / "app" / "v3" / "next.html").write_bytes(b"old page")
    (up / "app" / "a.js").write_bytes(b"a")
    pin, layer_dir = tmp_path / "upstream.json", tmp_path / "live"
    (layer_dir / "v3").mkdir(parents=True)
    (layer_dir / "v3" / "next.html").write_bytes(b"new page")
    pin.write_text(
        json.dumps(
            {
                "live": {"files": [{"path": "v3/next.html", "sha256": _sha(b"new page")}]},
                "github_files": live.github_files(up),
            }
        )
    )
    monkeypatch.setattr(live, "PIN", pin)
    monkeypatch.setattr(live, "LIVE", layer_dir)
    return {"up": up, "pin": pin, "live": layer_dir}


def test_the_committed_pin_names_what_the_box_never_takes() -> None:
    pin = json.loads((live.PIN).read_text())
    assert pin["live"]["not_taken"] == sorted(live._excluded())


def test_the_apis_site_read_follows_the_same_references_as_a_refresh() -> None:
    from jbrain.growbot import upstream_site

    assert [p.pattern for p in upstream_site._REFS] == [p.pattern for p in live._REFS]
    assert upstream_site.ENTRY == live.ENTRY


def test_a_lay_puts_the_pinned_bytes_over_the_checkout(layer: dict[str, Path]) -> None:
    live.lay(layer["up"])
    assert (layer["up"] / "app" / "v3" / "next.html").read_bytes() == b"new page"


def test_a_lay_refuses_a_live_file_off_its_pin(layer: dict[str, Path]) -> None:
    (layer["live"] / "v3" / "next.html").write_bytes(b"tampered")
    with pytest.raises(live.LiveError, match="sha256"):
        live.lay(layer["up"])
    assert (layer["up"] / "app" / "v3" / "next.html").read_bytes() == b"old page"


def test_a_lay_refuses_a_pinned_file_that_is_not_committed(layer: dict[str, Path]) -> None:
    (layer["live"] / "v3" / "next.html").unlink()
    with pytest.raises(live.LiveError, match="not committed"):
        live.lay(layer["up"])


def test_a_lay_refuses_a_checkout_that_is_not_the_one_the_files_were_taken_against(
    layer: dict[str, Path],
) -> None:
    (layer["up"] / "app" / "a.js").write_bytes(b"another commit")
    with pytest.raises(live.LiveError, match="refresh-live"):
        live.lay(layer["up"])
    # The pin is never rewritten by a lay.
    assert json.loads(layer["pin"].read_text())["github_files"][0]["path"] == "a.js"


def test_a_refresh_pins_what_differs_and_fails_on_a_pinned_file_gone(
    layer: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    site = {
        "v3/next.html": b'<script src="/v3/mod.js?v=1"></script><script>s.src="/late.js";</script>',
        "v3/mod.js": b"import x from './dep.mjs'; import('https://cdn.example/x.js');",
        "v3/dep.mjs": b"dep",
        "late.js": b"late",
        "a.js": b"a",
        # A path the site does not have, answered with its app page.
        "gone.js": b"<!DOCTYPE html><html>app</html>",
    }
    asked: list[str] = []

    def get(rel: str) -> bytes | None:
        asked.append(rel)
        return site.get(rel)

    monkeypatch.setattr(live, "_get", get)
    newer = live.refresh(layer["up"], "2026-12-22")
    assert newer == ["late.js", "v3/dep.mjs", "v3/mod.js", "v3/next.html"]
    assert not any("cdn.example" in a for a in asked)
    pin = json.loads(layer["pin"].read_text())
    assert pin["live"]["taken"] == "2026-12-22"
    # What the box never takes rides with the pin, for the api's read of the site (U5).
    assert pin["live"]["not_taken"] == sorted(live._excluded())
    assert {e["path"] for e in pin["live"]["files"]} == set(newer)
    assert (layer["live"] / "late.js").read_bytes() == b"late"
    assert live._served("gone.js", site["gone.js"]) is None
    assert live._served("x.html", b"<!doctype html>") == b"<!doctype html>"

    del site["late.js"]
    with pytest.raises(live.LiveError, match="no longer served: late.js"):
        live.refresh(layer["up"])


@pytest.mark.parametrize(
    ("ref", "want"),
    [
        ("/v3/x.js?v=2#a", "v3/x.js"),
        ("./y.mjs", "v3/y.mjs"),
        ("../../../../etc/passwd.js", "etc/passwd.js"),
        ("//cdn.example/x.js", None),
        ("https://cdn.example/x.js", None),
        ("/img.png", None),
    ],
)
def test_a_reference_resolves_inside_the_site_or_not_at_all(ref: str, want: str | None) -> None:
    assert live._resolve("v3/next.html", ref) == want


_PAGE = "a/*X{*/var X_ON=1;f(X_ON);/*}X*/b"


@pytest.mark.parametrize(
    ("page", "match"),
    [
        ("a b", "missing or unbalanced"),
        ("a/*X{*/x", "missing or unbalanced"),
        ("a/*X{*/ /*X{*/ x /*}X*/ /*}X*/", "nested|unbalanced"),
        (_PAGE + "if(X_ON)g();", "X_ON is read outside"),
        # One guarded read does not excuse a bare one beside it.
        (_PAGE + 'if(typeof X_ON!=="undefined"&&X_ON)g(); if(X_ON)h();', "X_ON is read outside"),
    ],
)
def test_a_fence_strip_refuses_what_it_cannot_cut_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: str, match: str
) -> None:
    (tmp_path / "p.html").write_text(page)
    monkeypatch.setattr(apply, "STRIPPED_FENCES", {"p.html": ("X",)})
    with pytest.raises(apply.PatchError, match=match):
        apply._strip_fences(tmp_path)


def test_a_fence_strip_cuts_the_family_and_keeps_guarded_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "p.html").write_text(_PAGE + 'if(typeof S_ON!=="undefined"&&S_ON)g();/*S{*/s/*}S*/')
    monkeypatch.setattr(apply, "STRIPPED_FENCES", {"p.html": ("X", "S")})
    apply._strip_fences(tmp_path)
    assert (tmp_path / "p.html").read_text() == 'abif(typeof S_ON!=="undefined"&&S_ON)g();'
    with pytest.raises(apply.PatchError, match="missing"):
        monkeypatch.setattr(apply, "STRIPPED_FENCES", {"nope.html": ("X",)})
        apply._strip_fences(tmp_path)


def test_a_dashed_familys_switch_is_named_without_its_dash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "p.html").write_text("a/*S-T{*/var ST_ON=1;/*}S-T*/if(ST_ON)g();")
    monkeypatch.setattr(apply, "STRIPPED_FENCES", {"p.html": ("S-T",)})
    with pytest.raises(apply.PatchError, match="ST_ON is read outside"):
        apply._strip_fences(tmp_path)
