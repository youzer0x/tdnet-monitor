"""日次 JSON（docs/data/YYYY-MM-DD.json）の列挙と書き込みの共通処理。

main.py / pdf_archive.py / mirror_backfill.py が同じ置き場を別々に走査・上書きしていたため、
ファイル名の解釈と書き込み方をここに一本化する。

- 列挙: `manifest.json` と日付でない名前を除き、(日付, パス) を日付昇順で返す。
- 書き込み: 一時ファイルに書いてから os.replace で差し替える（アトミック）。
  ワークフローは step が timeout で落ちても docs/data をコミットするため、書き込み途中で
  プロセスが止まると壊れた JSON がそのまま公開され、以後その日の実行が読み込みで失敗する。
"""

import glob
import json
import os
from datetime import date

# 日次データの保持期間（ローリング）。開示日から RETAIN_DAYS 日以内のものだけを
# GitHub 上で管理し、それより古い日次 JSON と Release 上の PDF は削除する。
# 配信元 TDnet は PDF を約30日で消すため、ここで消した分は復元不可。
RETAIN_DAYS = 90

MANIFEST_NAME = "manifest.json"
_TMP_SUFFIX = ".tmp"   # `*.json` の走査に掛からない拡張子にする


def daily_json_path(data_dir: str, d: date) -> str:
    """その日の日次 JSON のパス。"""
    return os.path.join(data_dir, f"{d.isoformat()}.json")


def file_date(path: str) -> date | None:
    """日次 JSON のファイル名（YYYY-MM-DD.json）から日付を取り出す。該当しなければ None。"""
    name = os.path.basename(path)
    if not name.endswith(".json") or name == MANIFEST_NAME:
        return None
    try:
        return date.fromisoformat(name[:-len(".json")])
    except ValueError:
        return None


def iter_daily_files(data_dir: str, newest_first: bool = False) -> list[tuple[date, str]]:
    """data_dir 内の日次 JSON を (日付, パス) で返す。既定は日付昇順。

    manifest.json・日付でない名前のファイルは含めない。data_dir が無ければ空。
    """
    found = []
    for path in glob.glob(os.path.join(data_dir, "*.json")):
        d = file_date(path)
        if d is not None:
            found.append((d, path))
    found.sort(reverse=newest_first)
    return found


def write_json_atomic(path: str, obj, indent: int | None = 2, trailing_newline: bool = False) -> None:
    """JSON を一時ファイル経由で書き、os.replace で差し替える。

    書き込みや直列化に失敗した場合は元のファイルに触れず、一時ファイルも残さない。
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + _TMP_SUFFIX
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=indent)
            if trailing_newline:
                f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
