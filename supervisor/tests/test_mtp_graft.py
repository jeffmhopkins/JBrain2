"""`deploy/mtpgraft/graft.py`: patching an upstream MTP-only update into weights.

The sync never re-hashes a present shard, so this is the only way a box holding Qwen4's
first release gets the 2026-12-07 MTP head. Every refusal path matters as much as the
happy one: a wrong write corrupts a 25 GB file the owner cannot re-download by hand.
"""

from __future__ import annotations

import hashlib
import importlib.util
import struct
import sys
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load():
    spec = importlib.util.spec_from_file_location(
        "mtp_graft", DEPLOY / "mtpgraft" / "graft.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mtp_graft"] = mod
    spec.loader.exec_module(mod)
    return mod


g = _load()

REPO, OLD, NEW = "u/m", "a" * 40, "b" * 40
REL = "Q4/m-00001-of-00002.gguf"
ALIGN = 32


def _s(b: bytes) -> bytes:
    return struct.pack("<Q", len(b)) + b


def _gguf(mtp_fill: int, *, nextn: bool = True) -> bytes:
    """A tiny GGUF: 3 blocks, the last one MTP, its tensors between ordinary ones."""
    kv = [
        (b"general.architecture", 8, _s(b"qwen4exp")),
        (b"general.alignment", 4, struct.pack("<I", ALIGN)),
        (b"qwen4exp.block_count", 4, struct.pack("<I", 3)),
        (b"tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + _s(b"a") + _s(b"bc")),
    ]
    if nextn:
        kv.append((b"qwen4exp.nextn_predict_layers", 4, struct.pack("<I", 1)))
    # (name, size): offsets are assigned in this order, so the MTP tensors sit mid-file.
    tensors = [
        (b"blk.0.w", 64),
        (b"blk.2.nextn.a", 64),
        (b"blk.2.nextn.b", 32),
        (b"blk.1.w", 64),
    ]
    head = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(kv))
    for k, t, v in kv:
        head += _s(k) + struct.pack("<I", t) + v
    off, body = 0, b""
    for name, size in tensors:
        head += (
            _s(name)
            + struct.pack("<I", 1)
            + struct.pack("<Q", size)
            + struct.pack("<I", 0)
        )
        head += struct.pack("<Q", off)
        fill = mtp_fill if name.startswith(b"blk.2.") else 7
        body += bytes([fill]) * size
        off += size
    head += b"\0" * ((-len(head)) % ALIGN)
    return head + body


class Remote:
    def __init__(self, old: bytes, new: bytes) -> None:
        self.files = {OLD: old, NEW: new}
        self.fetches: list[tuple[int, int]] = []

    def info(self, repo: str, rev: str, path: str):
        assert (repo, path) == (REPO, REL)
        b = self.files[rev]
        return len(b), hashlib.sha256(b).hexdigest()

    def fetch(self, repo: str, rev: str, path: str, a: int, b: int, out) -> None:
        assert rev == NEW
        self.fetches.append((a, b))
        out.write(self.files[rev][a:b])


@pytest.fixture
def setup(tmp_path: Path):
    old, new = _gguf(1), _gguf(2)
    model_dir = tmp_path / "qwen4"
    f = model_dir / REL
    f.parent.mkdir(parents=True)
    f.write_bytes(old)
    return model_dir, f, old, new, Remote(old, new)


def _graft(model_dir: Path, f: Path, r: Remote) -> str:
    return g.graft_file(
        f,
        REL,
        REPO,
        OLD,
        NEW,
        g.State(model_dir),
        remote_info=r.info,
        fetch=r.fetch,
        log=lambda _s: None,
    )


def test_layout_is_the_mtp_tensors_and_only_them() -> None:
    old, new = _gguf(1), _gguf(2)
    lay = g.parse_layout(old, len(old))
    diff = [i for i in range(len(old)) if old[i] != new[i]]
    assert (lay.lo, lay.hi) == (diff[0], diff[-1] + 1)


def test_grafts_the_old_release_into_the_new_one(setup) -> None:
    model_dir, f, _old, new, r = setup
    assert _graft(model_dir, f, r) == "grafted"
    assert f.read_bytes() == new
    lay = g.parse_layout(new, len(new))
    # The header (to compare) and the MTP range, never the whole file.
    assert r.fetches == [(0, lay.header_end), (lay.lo, lay.hi)]
    assert [p.name for p in (model_dir / g.STATE_DIR).iterdir()] == ["verified.json"]


def test_a_verified_file_costs_no_network_and_no_hash(setup, monkeypatch) -> None:
    model_dir, f, *_rest, r = setup
    _graft(model_dir, f, r)

    def offline(*_a):
        raise OSError("network down")

    r.info = offline  # type: ignore[method-assign]
    monkeypatch.setattr(
        g, "_hash_range", lambda *a: pytest.fail("hashed a verified file")
    )
    assert _graft(model_dir, f, r) == "current"


def test_a_file_changed_after_verification_is_checked_again(setup) -> None:
    model_dir, f, old, new, r = setup
    _graft(model_dir, f, r)
    f.write_bytes(old)  # replaced by hand: a new stat, so the record no longer vouches
    assert _graft(model_dir, f, r) == "grafted"
    assert f.read_bytes() == new


def test_a_fresh_download_of_the_new_release_is_recorded_not_patched(setup) -> None:
    model_dir, f, _old, new, r = setup
    f.write_bytes(new)
    assert _graft(model_dir, f, r) == "current"
    assert f.read_bytes() == new


def test_a_file_differing_outside_the_mtp_range_is_left_alone(setup) -> None:
    model_dir, f, old, _new, r = setup
    tampered = bytearray(old)
    tampered[-1] ^= 0xFF
    f.write_bytes(bytes(tampered))
    with pytest.raises(g.GraftError, match="would not match"):
        _graft(model_dir, f, r)
    assert f.read_bytes() == bytes(tampered)


def test_a_differing_header_is_refused_before_any_hash(setup) -> None:
    model_dir, f, _old, new, r = setup
    r.files[NEW] = new.replace(b"qwen4exp", b"qwen4exq", 1)
    with pytest.raises(g.GraftError, match="header"):
        _graft(model_dir, f, r)


def test_an_update_beyond_the_mtp_range_is_refused(setup) -> None:
    model_dir, f, old, new, r = setup
    wider = bytearray(new)
    wider[-1] ^= (
        0xFF  # a non-MTP tensor changed too: grafting the range cannot reach it
    )
    r.files[NEW] = bytes(wider)
    with pytest.raises(g.GraftError, match="would not match"):
        _graft(model_dir, f, r)
    assert f.read_bytes() == old


def test_an_identical_file_in_both_releases_is_untouched(setup) -> None:
    model_dir, f, old, _new, r = setup
    r.files[NEW] = old
    assert _graft(model_dir, f, r) == "unchanged"
    assert r.fetches == []


def test_a_size_change_is_not_a_graft(setup) -> None:
    model_dir, f, _old, new, r = setup
    r.files[NEW] = new + b"\0" * ALIGN
    with pytest.raises(g.GraftError, match="not graftable"):
        _graft(model_dir, f, r)


def test_an_interrupted_write_heals_on_the_next_run(setup) -> None:
    model_dir, f, old, new, r = setup
    lay = g.parse_layout(new, len(new))
    f.write_bytes(old[: lay.lo] + new[lay.lo : lay.lo + 8] + old[lay.lo + 8 :])
    assert _graft(model_dir, f, r) == "grafted"
    assert f.read_bytes() == new


def test_an_unreadable_header_is_a_refusal_not_a_crash() -> None:
    with pytest.raises(g.GraftError, match="unreadable"):
        # One key promised, none present: the parse runs off the end of the bytes.
        g.parse_layout(b"GGUF" + struct.pack("<IQQ", 3, 0, 1), 64)


def test_a_symlinked_file_is_never_written_through(setup, tmp_path: Path) -> None:
    model_dir, f, old, _new, r = setup
    outside = tmp_path / "outside.gguf"
    outside.write_bytes(old)
    f.unlink()
    f.symlink_to(outside)
    m = {
        "id": model_dir.name,
        "hf_repo": REPO,
        "gguf_include": "*.gguf",
        "hf_revision": NEW,
        "mtp_graft_from": OLD,
    }
    assert g.run(model_dir.parent, [m], remote_info=r.info, fetch=r.fetch) == 0
    assert outside.read_bytes() == old and r.fetches == []


def test_no_mtp_layer_declared_is_refused() -> None:
    b = _gguf(1, nextn=False)
    with pytest.raises(g.GraftError, match="no MTP layer"):
        g.parse_layout(b, len(b))


def test_run_walks_only_models_that_name_a_graft(setup) -> None:
    model_dir, f, _old, new, r = setup
    (model_dir / ".cache").mkdir()
    (model_dir / ".cache" / "x-00001-of-00002.gguf").write_bytes(b"partial")
    hf_meta = model_dir / ".cache/huggingface/download" / f"{REL}.metadata"
    hf_meta.parent.mkdir(parents=True)
    hf_meta.write_text("old commit")
    lines: list[str] = []
    base = {
        "id": model_dir.name,
        "hf_repo": REPO,
        "gguf_include": "*-00001-of-00002.gguf",
    }
    manifest = [
        {**base, "hf_revision": NEW, "mtp_graft_from": OLD},
        {**base, "id": "other", "hf_revision": NEW, "mtp_graft_from": ""},
    ]
    refused = g.run(
        model_dir.parent, manifest, remote_info=r.info, fetch=r.fetch, log=lines.append
    )
    assert refused == 0
    assert f.read_bytes() == new
    assert lines[-1] == f"{model_dir.name}/{REL}: grafted"
    assert not (model_dir / ".cache/huggingface/download" / f"{REL}.metadata").exists()
    assert (
        len(lines) == 2
    )  # the fetch line and the outcome; the .cache partial is skipped


def test_run_counts_a_refusal_and_keeps_going(setup) -> None:
    model_dir, f, _old, _new, r = setup
    f.write_bytes(b"GGUF" + b"\0" * 20)

    def boom(*_a):
        raise ValueError("a reply that is not JSON")

    lines: list[str] = []
    m = {
        "id": model_dir.name,
        "hf_repo": REPO,
        "gguf_include": "*.gguf",
        "hf_revision": NEW,
        "mtp_graft_from": OLD,
    }
    assert (
        g.run(model_dir.parent, [m], remote_info=boom, fetch=r.fetch, log=lines.append)
        == 1
    )
    assert "MTP GRAFT REFUSED" in lines[0]


def test_the_sync_grafts_on_both_its_paths() -> None:
    text = (DEPLOY / "local-models-sync.sh").read_text()
    calls = [i for i, ln in enumerate(text.splitlines()) if ln.strip() == "graft_mtp"]
    # The routine-update fast path (which exits early) and the full sync after
    # downloads.
    assert len(calls) == 2
    assert (
        "src/deploy/mtpgraft:/graft:ro" in text and "python -I /graft/graft.py" in text
    )


def test_the_sync_defers_while_any_engine_runs() -> None:
    # docker ANDs label filters, so both services in one `docker ps` matches nothing and
    # the graft would run under a live engine: one query per service.
    text = (DEPLOY / "local-models-sync.sh").read_text()
    body = text[
        text.index("graft_mtp() {") : text.index("docker run --rm --name jbrain-mtp")
    ]
    assert "for svc in gufo local-llm flash-next; do" in body
    assert body.count("--filter") == 1 and "return 0" in body


def test_a_malformed_state_file_starts_over(setup) -> None:
    model_dir, f, _old, new, r = setup
    (model_dir / g.STATE_DIR).mkdir()
    (model_dir / g.STATE_DIR / "verified.json").write_text('["not", "a", "map"]')
    assert _graft(model_dir, f, r) == "grafted"
    assert f.read_bytes() == new
