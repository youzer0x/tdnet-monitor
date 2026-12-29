"""pdf_archive.py の単体テスト（ネット非接触・gh 非依存）。

対象：pdf_id / _is_transient / _needs_mirror / remirror_recent（対象選定）/ _run_gh（再試行・打ち切り）/
      タグの解釈 / cleanup_expired_assets（削除対象の選定）/ refresh_tdnet_availability（通信しない分岐）。
GitHub Releases への実際の退避（mirror_json_file の本体）は gh とネットに依存するため対象外。
"""
import json
import os
import subprocess
from datetime import date

import pytest

import pdf_archive as pa


@pytest.fixture(autouse=True)
def _reset_gh_state():
    """「GitHub が使えない」判断はモジュール変数なので、テスト間で持ち越さない。"""
    pa.reset_gh_state()
    yield
    pa.reset_gh_state()


TDNET = "https://www.release.tdnet.info/inbs/140120260917000001.pdf"
REL = "https://github.com/o/r/releases/download/pdf-20260917/140120260917000001.pdf"


def test_pdf_id_strips_path_and_extension():
    assert pa.pdf_id(TDNET) == "140120260917000001"
    assert pa.pdf_id(REL + "?x=1") == "140120260917000001"
    assert pa.pdf_id("") is None
    assert pa._pdf_id is pa.pdf_id   # 後方互換 alias


def test_is_transient_true_for_5xx_and_rate_limit_and_network():
    for blob in ["HTTP 503: No server is currently available to service your request.",
                 "HTTP 502: Bad Gateway",
                 "You have exceeded a secondary rate limit",
                 "API rate limit exceeded for user",
                 "read: connection reset by peer"]:
        assert pa._is_transient(blob) is True, blob


def test_is_transient_false_for_permanent_errors():
    for blob in ["release not found", "HTTP 404: Not Found", "HTTP 422: Validation Failed", ""]:
        assert pa._is_transient(blob) is False, blob


def test_needs_mirror():
    assert pa._needs_mirror({"items": [{"pdf_url": TDNET}]}) is True
    assert pa._needs_mirror({"items": [{"pdf_url": REL}, {"pdf_url": "", "pdf_expired": True}]}) is False
    assert pa._needs_mirror({"items": []}) is False


def test_remirror_recent_selects_window_and_tdnet_only(tmp_path, monkeypatch):
    def _w(name, url):
        (tmp_path / name).write_text(json.dumps({"date": name[:-5], "items": [{"pdf_url": url}]}),
                                     encoding="utf-8")

    _w("2026-09-17.json", TDNET)   # today → 対象外（当日分は main が処理する）
    _w("2026-09-16.json", TDNET)   # 対象
    _w("2026-09-15.json", REL)     # 退避済み → 通信しない
    _w("2026-09-01.json", TDNET)   # 窓の外
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")

    calls = []

    def _fake_mirror(fp, repo=None):
        calls.append(os.path.basename(fp))
        return {"archived": 1, "already": 0, "expired": 0, "error": 0, "skip": 0}

    monkeypatch.setattr(pa, "mirror_json_file", _fake_mirror)
    st = pa.remirror_recent(str(tmp_path), today=date(2026, 9, 17), lookback_days=10)
    assert calls == ["2026-09-16.json"]
    assert st == {"checked": 2, "mirrored": 1, "archived": 1, "error": 0}


def test_run_gh_retries_on_transient_then_succeeds(monkeypatch):
    results = [subprocess.CompletedProcess(["gh"], 1, "", "HTTP 503: No server is currently available"),
               subprocess.CompletedProcess(["gh"], 0, "ok", "")]
    monkeypatch.setattr(pa.subprocess, "run", lambda cmd, **kw: results.pop(0))
    sleeps = []
    monkeypatch.setattr(pa.time, "sleep", lambda s: sleeps.append(s))
    res = pa._run_gh(["gh", "x"], "x")
    assert res.returncode == 0 and sleeps == [30]


def test_run_gh_does_not_retry_on_permanent_error(monkeypatch):
    calls = []

    def _run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "release not found")

    monkeypatch.setattr(pa.subprocess, "run", _run)
    monkeypatch.setattr(pa.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("must not sleep")))
    res = pa._run_gh(["gh", "x"], "x")
    assert res.returncode == 1 and len(calls) == 1


# ── タグ・パートの解釈（保持期間の削除判定に使う）──────────────
def test_tag_helpers_roundtrip_and_reject_foreign_tags():
    d = date(2026, 9, 17)
    assert pa._part_tag(d, 1) == "pdf-20260917" and pa._part_tag(d, 3) == "pdf-20260917-3"
    assert pa._tag_date("pdf-20260917") == d and pa._tag_date("pdf-20260917-3") == d
    assert pa._part_num("pdf-20260917") == 1 and pa._part_num("pdf-20260917-3") == 3
    # 日次リリース以外・不正な日付は「日付不明」＝削除対象にしない
    for tag in ["v1.0.0", "pdf-202609", "pdf-20261340", "pdf-20260917-x", "xpdf-20260917"]:
        assert pa._tag_date(tag) is None, tag


def test_sample_indices_spreads_over_range():
    assert pa._sample_indices(0, 3) == []
    assert pa._sample_indices(2, 3) == [0, 1]
    assert pa._sample_indices(10, 1) == [0]
    assert pa._sample_indices(10, 3) == [0, 4, 9]


# ── _run_gh（打ち切り）──────────────────────────────────────
def _transient(cmd, **kw):
    return subprocess.CompletedProcess(cmd, 1, "", "HTTP 503: No server is currently available")


def test_run_gh_gives_up_without_trailing_sleep_and_skips_later_calls(monkeypatch):
    calls, sleeps = [], []

    def _run(cmd, **kw):
        calls.append(cmd)
        return _transient(cmd)

    monkeypatch.setattr(pa.subprocess, "run", _run)
    monkeypatch.setattr(pa.time, "sleep", sleeps.append)

    res = pa._run_gh(["gh", "a"], "a", attempts=3)
    assert res.returncode == 1 and len(calls) == 3
    assert sleeps == [30, 60]                    # 最後の試行の後は待たない
    assert pa.gh_unavailable() is True

    # GitHub が使えないと判断した後は、gh を起動せず即座に失敗を返す（待ち時間を積み上げない）
    res2 = pa._run_gh(["gh", "b"], "b")
    assert res2.returncode != 0 and len(calls) == 3 and sleeps == [30, 60]

    pa.reset_gh_state()
    assert pa.gh_unavailable() is False


def test_run_gh_treats_hung_gh_as_unavailable(monkeypatch):
    calls = []

    def _run(cmd, **kw):
        calls.append(kw.get("timeout"))
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(pa.subprocess, "run", _run)
    monkeypatch.setattr(pa.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("must not sleep")))
    res = pa._run_gh(["gh", "x"], "x")
    assert res.returncode != 0 and calls == [pa.GH_TIMEOUT]      # 固まった gh は1回で見切る
    assert pa.gh_unavailable() is True


def test_run_gh_permanent_error_does_not_mark_unavailable(monkeypatch):
    monkeypatch.setattr(pa.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "release not found"))
    pa._run_gh(["gh", "x"], "x")
    assert pa.gh_unavailable() is False


# ── mirror_json_file（GitHub が使えない時は触らない）───────────
def test_mirror_json_file_leaves_json_untouched_when_github_unavailable(tmp_path, monkeypatch):
    p = tmp_path / "2026-09-17.json"
    original = json.dumps({"date": "2026-09-17",
                           "items": [{"pdf_url": TDNET}, {"pdf_url": REL}, {"pdf_url": ""}]})
    p.write_text(original, encoding="utf-8")
    monkeypatch.setattr(pa.subprocess, "run", _transient)
    monkeypatch.setattr(pa.time, "sleep", lambda s: None)

    # PDF を取りに行かず（通信は pytest-socket が遮断）、JSON も書き換えない。未退避分は error で返す
    st = pa.mirror_json_file(str(p), repo="o/r")
    assert st == {"archived": 0, "already": 0, "expired": 0, "error": 1, "skip": 0}
    assert p.read_text(encoding="utf-8") == original


def test_mirror_json_file_skips_when_date_unknown(tmp_path):
    p = tmp_path / "notes.json"
    p.write_text(json.dumps({"items": [{"pdf_url": TDNET}]}), encoding="utf-8")
    assert pa.mirror_json_file(str(p), repo="o/r") == {"skip": 1}


# ── cleanup_expired_assets（削除対象の選定）────────────────────
def test_cleanup_expired_assets_deletes_only_dated_tags_before_cutoff(monkeypatch):
    tags = ["pdf-20260601", "pdf-20260601-2", "pdf-20260630", "pdf-20260701", "pdf-20260915"]
    monkeypatch.setattr(pa, "_list_release_tags", lambda repo: tags)
    deleted = []

    def _gh(cmd, what, attempts=6):
        assert cmd[:3] == ["gh", "release", "delete"]
        deleted.append(cmd[3])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pa, "_run_gh", _gh)
    st = pa.cleanup_expired_assets(repo="o/r", cutoff_date=date(2026, 7, 1), throttle=0)
    assert deleted == ["pdf-20260601", "pdf-20260601-2", "pdf-20260630"]     # cutoff 当日以降は残す
    assert st == {"deleted_releases": 3, "kept": 2, "unparsed": 0, "errors": 0}


def test_cleanup_expired_assets_dry_run_deletes_nothing(monkeypatch):
    monkeypatch.setattr(pa, "_list_release_tags", lambda repo: ["pdf-20260601", "pdf-20260915"])
    monkeypatch.setattr(pa, "_run_gh", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call gh")))
    st = pa.cleanup_expired_assets(repo="o/r", cutoff_date=date(2026, 7, 1), dry_run=True, throttle=0)
    assert st["deleted_releases"] == 1 and st["kept"] == 1


# ── refresh_tdnet_availability（通信しない分岐）────────────────
def test_refresh_tdnet_availability_offline_branches(tmp_path):
    def _w(name, **top):
        (tmp_path / name).write_text(json.dumps({"date": name[:-5], "items": [{"pdf_url": REL}], **top}),
                                     encoding="utf-8")

    _w("2026-09-17.json")                              # 当日 → True（プローブ省略）
    _w("2026-07-01.json")                              # 保持上限より古い → False（プローブ省略）
    _w("2026-06-30.json", tdnet_available=False)       # 確定済み → 触らない
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")
    (tmp_path / "2026-09-16.json").write_text("{broken", encoding="utf-8")

    st = pa.refresh_tdnet_availability(str(tmp_path), today=date(2026, 9, 17), throttle=0)
    assert st == {"alive": 1, "dead": 1, "skipped": 1, "changed": 2, "unparsed": 1}

    def _flag(name):
        return json.loads((tmp_path / name).read_text(encoding="utf-8"))["tdnet_available"]

    assert _flag("2026-09-17.json") is True and _flag("2026-07-01.json") is False
    assert not list(tmp_path.glob("*.tmp"))            # 書きかけを残さない
