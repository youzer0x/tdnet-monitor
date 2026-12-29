"""daily_store.py の単体テスト（日次 JSON の列挙とアトミック書き込み。tmp_path のみ使用）。"""
import json
from datetime import date

import pytest

import daily_store as ds


def _touch(dirpath, *names):
    for name in names:
        (dirpath / name).write_text("{}", encoding="utf-8")


# ── ファイル名の解釈 ─────────────────────────────────────────
def test_file_date_parses_only_daily_json_names():
    assert ds.file_date("docs/data/2026-07-03.json") == date(2026, 7, 3)
    assert ds.file_date("2026-07-03.json") == date(2026, 7, 3)
    assert ds.file_date("docs/data/manifest.json") is None
    assert ds.file_date("docs/data/notes.json") is None
    assert ds.file_date("docs/data/2026-13-40.json") is None        # 日付として不正
    assert ds.file_date("docs/data/2026-07-03.json.tmp") is None    # 書きかけの一時ファイル


def test_daily_json_path(tmp_path):
    assert ds.daily_json_path(str(tmp_path), date(2026, 7, 3)) == str(tmp_path / "2026-07-03.json")


# ── 列挙 ────────────────────────────────────────────────────
def test_iter_daily_files_sorted_and_skips_non_daily(tmp_path):
    _touch(tmp_path, "2026-07-02.json", "2026-07-10.json", "2026-07-01.json",
           "manifest.json", "notes.json", "2026-07-03.json.tmp", "2026-07-04.txt")

    asc = ds.iter_daily_files(str(tmp_path))
    assert [d for d, _ in asc] == [date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 10)]
    assert all(ds.file_date(p) == d for d, p in asc)

    desc = ds.iter_daily_files(str(tmp_path), newest_first=True)
    assert [d for d, _ in desc] == [date(2026, 7, 10), date(2026, 7, 2), date(2026, 7, 1)]


def test_iter_daily_files_missing_dir_is_empty(tmp_path):
    assert ds.iter_daily_files(str(tmp_path / "nope")) == []


# ── アトミック書き込み ──────────────────────────────────────
def test_write_json_atomic_writes_and_leaves_no_temp(tmp_path):
    p = tmp_path / "sub" / "2026-07-03.json"          # 親ディレクトリも作る
    ds.write_json_atomic(str(p), {"date": "2026-07-03", "items": [{"title": "開示"}]})
    assert json.loads(p.read_text(encoding="utf-8")) == {"date": "2026-07-03", "items": [{"title": "開示"}]}
    assert [f.name for f in p.parent.iterdir()] == ["2026-07-03.json"]


def test_write_json_atomic_keeps_existing_file_formats(tmp_path):
    # 既存の保存形式を変えない（日次 JSON: indent=2・末尾改行なし／manifest: 1行／キャッシュ: 末尾改行あり）
    daily, manifest, cache = tmp_path / "d.json", tmp_path / "m.json", tmp_path / "c.json"
    ds.write_json_atomic(str(daily), {"a": [1], "名": "値"})
    ds.write_json_atomic(str(manifest), {"dates": ["2026-07-03"]}, indent=None)
    ds.write_json_atomic(str(cache), {"a": 1}, trailing_newline=True)
    assert daily.read_text(encoding="utf-8") == '{\n  "a": [\n    1\n  ],\n  "名": "値"\n}'
    assert manifest.read_text(encoding="utf-8") == '{"dates": ["2026-07-03"]}'
    assert cache.read_text(encoding="utf-8") == '{\n  "a": 1\n}\n'


def test_write_json_atomic_failure_keeps_original_and_cleans_temp(tmp_path):
    p = tmp_path / "2026-07-03.json"
    p.write_text('{"items": [1, 2, 3]}', encoding="utf-8")
    with pytest.raises(TypeError):
        ds.write_json_atomic(str(p), {"items": [object()]})      # 直列化できない → 途中で失敗
    # 元のファイルは壊れず、書きかけの一時ファイルも残らない
    assert json.loads(p.read_text(encoding="utf-8")) == {"items": [1, 2, 3]}
    assert [f.name for f in tmp_path.iterdir()] == ["2026-07-03.json"]
