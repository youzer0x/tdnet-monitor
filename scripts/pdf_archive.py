"""適時開示PDFを GitHub Releases へ自前保存（ミラー）するモジュール。

TDnet の配信サーバ (release.tdnet.info) は PDF を約1か月（スライド式）しか
保持せず、それより古い PDF は削除される。一覧(JSON)はリポジトリに恒久保存
しているのに、PDFリンクは消えゆく配信元を指しているため、古い開示の PDF を
開くと 404 になる。これを解消するため、取得時に PDF を GitHub Release アセット
へ退避し、JSON のリンクを恒久URLへ書き換える。

設計:
  - 1営業日 = 1リリース（タグ `pdf-YYYYMMDD`。決算ピーク日は `-2`, `-3` … の追加パート）。
    アセット名は `{TDnet PDF ID}.pdf`。
  - 退避済み（Release に同名アセットが既にある）PDF は再取得・再アップロードしない（冪等）。
  - 退避できた項目は pdf_url を Release アセットURLへ書き換える。
  - 配信元から既に消えている (404/410) 項目は pdf_url="" とし pdf_expired=True を付す。
  - アップロード失敗・一時エラーの項目は pdf_url を据え置き、次回実行で再試行する
    （remirror_recent が直近数日分の JSON を毎回見直して拾う）。
  - GitHub 側の障害が長引いて再試行を使い切ったら、その実行での gh 操作は打ち切る
    （退避待ちで通知が遅れるのを防ぐ。残りは次回以降の実行が続きから処理する）。

外部の第三者アーカイブには一切依存しない。アップロードは `gh` CLI（GitHub Actions
では自動認証、ローカルでは `gh auth login` 済みであること）を使う。
"""

import os
import re
import sys
import json
import time
import shutil
import tempfile
import subprocess
from datetime import date, timedelta

import requests

from daily_store import RETAIN_DAYS, file_date, iter_daily_files, write_json_atomic

# 既に退避済みの URL（GitHub Release アセット）を見分けるための目印
ARCHIVE_URL_MARKER = "/releases/download/"
# 配信元（ここを指している間は退避前）
TDNET_HOST = "release.tdnet.info"
# TDnet 原本(ブラウザ内表示できる)PDF の URL ベース。スクレイパが生成する元 URL と一致
# させる（tdnet_scraper.py 参照）。退避後の Release URL からでも ID で再構成できる。
TDNET_PDF_BASE = "https://www.release.tdnet.info/inbs/"
# リモートから owner/repo を取れない場合のフォールバック
DEFAULT_REPO = "youzer0x/tdnet-monitor"

_UA = "Mozilla/5.0 (compatible; tdnet-monitor/1.0; +https://github.com/youzer0x/tdnet-monitor)"


def gh_available() -> bool:
    """gh CLI が使えるか。"""
    return shutil.which("gh") is not None


def repo_slug() -> str:
    """owner/repo を返す。GITHUB_REPOSITORY → git remote → フォールバックの順。"""
    slug = os.environ.get("GITHUB_REPOSITORY")
    if slug:
        return slug
    try:
        url = subprocess.check_output(
            ["git", "remote", "get-url", "origin"],
            stderr=subprocess.DEVNULL, text=True,
        ).strip()
    except Exception:
        return DEFAULT_REPO
    # git@host:owner/repo.git / https://github.com/owner/repo.git / ssh alias 対応
    m = re.search(r"[:/]([^/:]+/[^/:]+?)(?:\.git)?$", url)
    return m.group(1) if m else DEFAULT_REPO


# 1営業日 = 1リリース。決算ピーク日は開示が1日1000件超になり得るが、GitHub の
# 上限は「1リリースあたり1000アセット」のため、超過分は -2, -3 ... の追加リリース
# (パート)へ退避する。1リリースあたりは ASSET_CAP 未満に保つ。
ASSET_CAP = 900  # 1000未満の安全マージン


def _part_tag(d: date, part: int) -> str:
    """part<=1 -> pdf-YYYYMMDD, part>=2 -> pdf-YYYYMMDD-{part}."""
    base = "pdf-" + d.strftime("%Y%m%d")
    return base if part <= 1 else f"{base}-{part}"


def _release_title(d: date, part: int = 1) -> str:
    t = "TDnet PDF " + d.isoformat()
    return t if part <= 1 else f"{t} ({part})"


def _asset_base(repo: str, tag: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}"


def pdf_id(url: str) -> str | None:
    """PDF URL から ID（ファイル名の拡張子なし部分）を取り出す。

    TDnet 原本 URL でも Release アセット URL でも同じ ID になる（重複判定のキーに使う）。
    """
    if not url:
        return None
    name = url.rsplit("/", 1)[-1].split("?")[0]
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    return name or None


_pdf_id = pdf_id  # 後方互換


# 退避/期限切れ削除で対象とする日次リリースのタグ形式（無関係リリースに触れない）。
# pdf-YYYYMMDD（基本）と pdf-YYYYMMDD-N（決算ピーク日の追加パート）。
_RELEASE_TAG_RE = re.compile(r"^pdf-(\d{8})(?:-(\d+))?$")


def _tag_date(tag: str) -> date | None:
    """リリースタグ(pdf-YYYYMMDD[-N])から開示日を取り出す。不正なら None。

    保持判定はアセット名(訂正開示等で日付がずれ得る)ではなく、
    その開示が掲載された一覧の日付＝タグ日付で行う。
    """
    m = _RELEASE_TAG_RE.match(tag.strip())
    if not m:
        return None
    d8 = m.group(1)
    try:
        return date(int(d8[0:4]), int(d8[4:6]), int(d8[6:8]))
    except ValueError:
        return None


def _part_num(tag: str) -> int:
    """タグのパート番号（pdf-YYYYMMDD=1, pdf-YYYYMMDD-N=N）。"""
    m = _RELEASE_TAG_RE.match(tag.strip())
    return int(m.group(2)) if (m and m.group(2)) else 1


def _existing_assets(repo: str, tag: str) -> set[str]:
    """リリースに既に存在するアセット名の集合。リリースが無ければ空集合。"""
    res = _run_gh(
        ["gh", "release", "view", tag, "--repo", repo,
         "--json", "assets", "-q", ".assets[].name"],
        f"view {tag}",
    )
    if res.returncode != 0:
        return set()  # リリース未作成（即時に返る）、または取得不可
    return {ln.strip() for ln in res.stdout.splitlines() if ln.strip()}


def _is_rate_limited(blob: str) -> bool:
    b = blob.lower()
    return ("secondary rate limit" in b
            or "api rate limit exceeded" in b
            or "you have exceeded a secondary" in b
            or ("rate limit" in b and "exceeded" in b))


# GitHub 側の一時障害・ネットワーク断を示す文言（gh の stderr）。数十秒〜数分で解消するので再試行する。
_TRANSIENT_MARKERS = (
    "no server is currently available",   # GitHub の 503 本文
    "connection reset",
    "unexpected eof",
    "context deadline exceeded",
    "tls handshake timeout",
    "i/o timeout",
)
_HTTP_5XX_RE = re.compile(r"\bhttp\s*50[234]\b")

# gh 1回あたりの上限（秒）。通信が固まった gh が step の timeout まで居座るのを防ぐ。
GH_TIMEOUT = 600

# 一時エラーの再試行を使い切った（または gh が固まった）ら True。以後の gh 呼び出しは実行せず
# 即座に失敗を返す。GitHub 側の障害が長引いた時に、呼び出し1回ごとの再試行待ち（最大約12分）が
# 積み上がって通知まで辿り着けなくなるのを防ぐ。残りは次回以降の実行が続きから処理する（冪等）。
_gh_unavailable = False


def gh_unavailable() -> bool:
    """この実行中に GitHub が使えないと判断済みか。"""
    return _gh_unavailable


def reset_gh_state() -> None:
    """「GitHub が使えない」判断を取り消す（長時間の一括処理で対象ごとに仕切り直す用）。"""
    global _gh_unavailable
    _gh_unavailable = False


def _is_transient(blob: str) -> bool:
    """再試行すべき一時エラーか（レート制限 / HTTP 502-504 / 接続断）。"""
    b = blob.lower()
    return (_is_rate_limited(b)
            or bool(_HTTP_5XX_RE.search(b))
            or any(m in b for m in _TRANSIENT_MARKERS))


def _run_gh(cmd: list[str], what: str, attempts: int = 6) -> subprocess.CompletedProcess:
    """gh コマンドを実行。レート制限(403)・GitHub の一時障害(5xx)・接続断はバックオフ再試行する。

    二次レート制限(作成系の速度制限。数分で解除)や 503 を待ち越すのが主目的。
    一次の時間あたり上限を使い切った場合は短いバックオフでは解除されないため、
    数回で諦めて呼び出し側がエラー計上 → 後続の再実行で続きから処理する（冪等）。
    それ以外のエラー（存在しないリリース等）は即座に返す。

    再試行を使い切った、または gh が GH_TIMEOUT 秒応答しなかった場合は GitHub が使えないと
    判断し、以後の呼び出しは実行せずに失敗を返す（reset_gh_state で解除）。
    """
    global _gh_unavailable
    if _gh_unavailable:
        return subprocess.CompletedProcess(cmd, 1, "", "skipped: GitHub unavailable earlier in this run")
    res = None
    for i in range(attempts):
        try:
            res = subprocess.run(cmd, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=GH_TIMEOUT)
        except subprocess.TimeoutExpired:
            res = subprocess.CompletedProcess(cmd, 124, "", f"gh timed out after {GH_TIMEOUT}s")
            break  # 固まった gh を何度も待たない
        if res.returncode == 0:
            return res
        if not _is_transient((res.stderr or "") + (res.stdout or "")):
            return res  # 一時エラー以外は再試行しない
        if i == attempts - 1:
            break  # 最後の試行の後は待たない
        wait = min(300, 30 * (2 ** i))  # 30,60,120,240,300
        print(f"    … GitHub transient error on {what}; wait {wait}s and retry (attempt {i + 1})")
        time.sleep(wait)
    _gh_unavailable = True
    print(f"    ! giving up on {what}; skipping further gh calls in this run")
    return res


def _ensure_release(repo: str, tag: str, title: str) -> bool:
    """リリースが無ければ作成する。既存なら True。"""
    res = _run_gh(
        ["gh", "release", "create", tag, "--repo", repo,
         "--title", title, "--notes", title],
        f"create {tag}",
    )
    if res.returncode == 0:
        return True
    blob = (res.stderr + res.stdout).lower()
    if "already exists" in blob or "already_exists" in blob:
        return True
    print(f"    ! release create failed ({tag}): {res.stderr.strip()[:200]}")
    return False


# 二次レート制限(作成系の速度制限)を避けるため、小さめのチャンクで間隔を空けて投入する。
UPLOAD_CHUNK = 20
UPLOAD_PAUSE = 2.0  # チャンク間の待機(秒)


def _upload(repo: str, tag: str, files: list[str]) -> bool:
    """アセットをまとめてアップロード（引数長対策＋レート制限対策で小分け）。"""
    ok = True
    for i in range(0, len(files), UPLOAD_CHUNK):
        part = files[i:i + UPLOAD_CHUNK]
        res = _run_gh(
            ["gh", "release", "upload", tag, *part, "--repo", repo, "--clobber"],
            f"upload {tag}",
        )
        if res.returncode != 0:
            print(f"    ! upload failed ({tag}): {res.stderr.strip()[:200]}")
            ok = False
        elif UPLOAD_PAUSE:
            time.sleep(UPLOAD_PAUSE)
    return ok


def _download(session: requests.Session, url: str) -> tuple[str, bytes | None]:
    """PDF を取得。status は 'ok' / 'expired' / 'error'。"""
    for attempt in range(3):
        try:
            r = session.get(url, timeout=40)
        except requests.RequestException:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 200:
            if r.content[:4] == b"%PDF":
                return "ok", r.content
            return "error", None  # ソフト404 等（PDF でない）
        if r.status_code in (404, 410):
            return "expired", None
        time.sleep(2 * (attempt + 1))  # 403/429/5xx 等は一時エラーとして再試行
    return "error", None


def _probe(session: requests.Session, url: str) -> str:
    """TDnet 原本の生存を軽量に確認。'alive' / 'dead' / 'unknown'。

    まず HEAD（本文を取らない）。HEAD 非対応(403/405/501)時のみ GET で先頭 4 バイトを
    見て PDF か確認する。ネットワークエラー等は 'unknown'（判定を据え置く）。
    """
    try:
        r = session.head(url, timeout=20, allow_redirects=True)
    except requests.RequestException:
        return "unknown"
    if r.status_code == 200:
        return "alive"
    if r.status_code in (404, 410):
        return "dead"
    if r.status_code in (403, 405, 501):  # HEAD 不可 → GET で確認
        try:
            g = session.get(url, timeout=30, stream=True)
            code = g.status_code
            head4 = g.raw.read(4) if code == 200 else b""
            g.close()
        except requests.RequestException:
            return "unknown"
        if code == 200 and head4[:4] == b"%PDF":
            return "alive"
        if code in (404, 410):
            return "dead"
    return "unknown"


def _day_part_tags(repo: str, d: date) -> list[str]:
    """その日の既存パートタグを part 番号順に返す。"""
    ymd = d.strftime("%Y%m%d")
    found = []
    for tag in _list_release_tags(repo):
        m = _RELEASE_TAG_RE.match(tag)
        if m and m.group(1) == ymd:
            found.append((_part_num(tag), tag))
    found.sort()
    return [t for _, t in found]


def mirror_json_file(
    json_path: str,
    repo: str | None = None,
    throttle: float = 0.25,
) -> dict:
    """1つの日次 JSON を処理し、PDF を Release へ退避して pdf_url を書き換える。

    1営業日 = 1リリース。アセットが ASSET_CAP を超える日は追加パート
    (pdf-YYYYMMDD-2 ...) へ振り分ける。既存アセットは元のパートに留め、
    新規分だけ末尾パート→新パートの順に詰めるため冪等。
    戻り値は処理件数の内訳 dict。JSON は変更があれば上書き保存する。
    """
    repo = repo or repo_slug()
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    items = data.get("items", [])
    try:
        d = date.fromisoformat(data["date"]) if data.get("date") else file_date(json_path)
    except (ValueError, TypeError):
        d = None
    if d is None:
        print(f"    ! cannot determine date for {json_path}; skip")
        return {"skip": len(items)}

    # 既存パートのアセット配置と充填状況（冪等性のため既存は動かさない）
    asset_to_tag: dict[str, str] = {}
    part_fill: dict[str, int] = {}
    part_tags: list[str] = _day_part_tags(repo, d)
    for tag in part_tags:
        a = _existing_assets(repo, tag)
        part_fill[tag] = len(a)
        for name in a:
            asset_to_tag[name] = tag
    if _gh_unavailable:
        # 既存アセットの配置が分からないまま進めると、退避済みの PDF を取り直したり、
        # 配信元から消えた退避済み項目を「公開終了」と誤記録したりする。次回実行に任せる。
        pending = sum(1 for it in items if _points_to_tdnet(it))
        print(f"    ! GitHub unavailable; leaving {pending} PDFs for a later run")
        return {"archived": 0, "already": 0, "expired": 0, "error": pending, "skip": 0}
    if not part_tags:
        part_tags = [_part_tag(d, 1)]
        part_fill[part_tags[0]] = 0

    def target_part_tag() -> str:
        last = part_tags[-1]
        if part_fill.get(last, 0) < ASSET_CAP:
            return last
        tag = _part_tag(d, len(part_tags) + 1)  # 末尾が満杯 → 新パート
        part_tags.append(tag)
        part_fill[tag] = 0
        return tag

    session = requests.Session()
    session.headers["User-Agent"] = _UA

    tmpdir = tempfile.mkdtemp(prefix="tdnetpdf_")
    # part tag -> [(item, filepath, asset_url)]（アップロード成功後に書換え）
    queued: dict[str, list[tuple[dict, str, str]]] = {}
    stats = {"archived": 0, "already": 0, "expired": 0, "error": 0, "skip": 0}

    try:
        for it in items:
            url = it.get("pdf_url", "") or ""
            if not url:
                stats["skip"] += 1
                continue
            if ARCHIVE_URL_MARKER in url:
                stats["already"] += 1  # 退避済み
                continue

            pid = pdf_id(url)
            if not pid:
                stats["skip"] += 1
                continue
            name = pid + ".pdf"

            if name in asset_to_tag:
                # 既にどこかのパートにある → URL だけ差し替え（安全）
                tag = asset_to_tag[name]
                it["pdf_url"] = f"{_asset_base(repo, tag)}/{name}"
                it.pop("pdf_expired", None)
                stats["already"] += 1
                continue

            status, content = _download(session, url)
            if status == "ok":
                tag = target_part_tag()
                fp = os.path.join(tmpdir, name)
                with open(fp, "wb") as wf:
                    wf.write(content)
                asset_url = f"{_asset_base(repo, tag)}/{name}"
                queued.setdefault(tag, []).append((it, fp, asset_url))
                part_fill[tag] = part_fill.get(tag, 0) + 1
                asset_to_tag[name] = tag
                stats["archived"] += 1
            elif status == "expired":
                it["pdf_url"] = ""
                it["pdf_expired"] = True
                stats["expired"] += 1
            else:
                stats["error"] += 1  # 据え置き（次回再試行）
            if throttle:
                time.sleep(throttle)

        # パートごとにアップロードし、成功した分だけ URL を書き換える
        for tag, entries in queued.items():
            files = [fp for (_, fp, _) in entries]
            uploaded = (_ensure_release(repo, tag, _release_title(d, _part_num(tag)))
                        and _upload(repo, tag, files))
            if uploaded:
                for it, _fp, asset_url in entries:
                    it["pdf_url"] = asset_url
                    it.pop("pdf_expired", None)
            else:
                stats["archived"] -= len(entries)
                stats["error"] += len(entries)  # 書き換えず据え置き

        write_json_atomic(json_path, data)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    return stats


def _list_release_tags(repo: str) -> list[str]:
    """`pdf-YYYYMMDD[-N]` 形式の日次リリースタグ一覧。失敗時は空。"""
    res = _run_gh(
        ["gh", "release", "list", "--repo", repo, "--limit", "1000",
         "--json", "tagName", "-q", ".[].tagName"],
        "release list",
    )
    if res.returncode != 0:
        print(f"    ! release list failed: {res.stderr.strip()[:200]}")
        return []
    return [ln.strip() for ln in res.stdout.splitlines()
            if _RELEASE_TAG_RE.match(ln.strip())]


def _points_to_tdnet(item: dict) -> bool:
    """項目の PDF リンクがまだ配信元(TDnet)を指しているか（＝未退避）。"""
    url = item.get("pdf_url") or ""
    return TDNET_HOST in url and ARCHIVE_URL_MARKER not in url


def _needs_mirror(data: dict) -> bool:
    """日次 JSON に、まだ配信元(TDnet)を指したままの PDF が1件でもあるか。"""
    return any(_points_to_tdnet(it) for it in data.get("items", []))


def remirror_recent(
    data_dir: str,
    today: date,
    lookback_days: int = 10,
    repo: str | None = None,
) -> dict:
    """直近 lookback_days 日（today の前日まで）の日次 JSON のうち、退避し損ねた PDF が
    残るものだけ mirror_json_file で再退避する。

    退避失敗（GitHub 側の一時障害等）は「次回再試行」の設計だが、翌日以降の実行は自分の
    対象日の JSON しか触らないため、ここで過去数日分を毎回見直す。通常日は JSON を読むだけで
    通信は発生しない。冪等・非致命（呼び出し側で try/except する）。
    """
    stats = {"checked": 0, "mirrored": 0, "archived": 0, "error": 0}
    start = today - timedelta(days=lookback_days)
    for d, fp in iter_daily_files(data_dir):
        name = os.path.basename(fp)
        if not (start <= d < today):
            continue
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        stats["checked"] += 1
        if not _needs_mirror(data):
            continue
        print(f"  Re-mirroring {name} (PDFs still on TDnet)")
        st = mirror_json_file(fp, repo=repo)
        stats["mirrored"] += 1
        stats["archived"] += st.get("archived", 0)
        stats["error"] += st.get("error", 0)
    return stats


def cleanup_expired_assets(
    repo: str | None = None,
    cutoff_date: date | None = None,
    throttle: float = 0.1,
    max_deletes: int | None = None,
    dry_run: bool = False,
) -> dict:
    """保持期間を過ぎた日次リリース(PDF)を Release ごと削除する（ローリング保持）。

    タグ pdf-YYYYMMDD[-N] の日付が cutoff_date より前なら、その日のリリースを
    パートごと（pdf-YYYYMMDD も pdf-YYYYMMDD-N も）タグごと削除する。実際の
    リリースを走査するため JSON に依存しない（自己修復）。冪等・非致命。

    安全策:
      - 削除判定はタグ日付のみ（訂正開示でアセット名の日付がずれても安全）。
      - 対象タグは `pdf-YYYYMMDD[-N]` のみ（許可リスト）。日付不明は KEEP。
      - 1リリース=1日分なので、削除はリリース単位の確実な操作。
    """
    repo = repo or repo_slug()
    if cutoff_date is None:
        cutoff_date = date.today() - timedelta(days=RETAIN_DAYS)

    stats = {"deleted_releases": 0, "kept": 0, "unparsed": 0, "errors": 0}
    deleted = 0

    for tag in _list_release_tags(repo):
        if max_deletes is not None and deleted >= max_deletes:
            break
        td = _tag_date(tag)
        if td is None:
            stats["unparsed"] += 1          # 日付不明は絶対に消さない
            continue
        if td >= cutoff_date:
            stats["kept"] += 1               # 保持期間内
            continue
        # td < cutoff_date → 保持期間を過ぎた → リリースごと削除
        if dry_run:
            print(f"    [dry-run] would delete release {tag} ({td})")
            stats["deleted_releases"] += 1
            deleted += 1
            continue
        res = _run_gh(
            ["gh", "release", "delete", tag, "--cleanup-tag", "-y", "--repo", repo],
            f"delete {tag}",
        )
        if res.returncode == 0:
            stats["deleted_releases"] += 1
            deleted += 1
        else:
            stats["errors"] += 1
            print(f"    ! release delete failed ({tag}): {res.stderr.strip()[:200]}")
            if _gh_unavailable:
                break  # 残りは次回の実行で消す（冪等）
        if throttle:
            time.sleep(throttle)

    return stats


def _sample_indices(n: int, k: int) -> list[int]:
    """0..n-1 から最大 k 個を満遍なく(端と中間を含めて)抽出した index。"""
    if n <= 0 or k <= 0:
        return []
    if n <= k:
        return list(range(n))
    if k == 1:
        return [0]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def refresh_tdnet_availability(
    data_dir: str,
    today: date | None = None,
    max_probe_days: int = 45,
    samples: int = 3,
    throttle: float = 0.1,
) -> dict:
    """各日次 JSON に、その日の PDF が TDnet 原本でまだ閲覧可能かを示す
    `tdnet_available`(bool) を実応答で付与・更新する。

    フロントは tdnet_available!==false の日は原本(ブラウザ内表示)へ、false の日は
    退避済みアーカイブへリンクする。TDnet は投稿日基準で一律に取り下げる(スライド式)ため
    判定は日単位で十分。各日 samples 件をサンプリングし、1件でも生存なら True、
    全件 dead なら False、不明は据え置き(初回 None なら True)。固定日数では区切らない。

    コスト抑制:
      - 既に False の日は不変(取り下げは復活しない) → スキップ。
      - 当日(age<=0)は取得直後で確実に生存 → True(プローブ省略)。
      - age>max_probe_days は TDnet が保持しない領域 → False(プローブ省略)。
    冪等・非致命。変更があった JSON のみ上書き保存する。
    """
    today = today or date.today()
    session = requests.Session()
    session.headers["User-Agent"] = _UA

    stats = {"alive": 0, "dead": 0, "skipped": 0, "changed": 0, "unparsed": 0}

    for name_date, fp in iter_daily_files(data_dir):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            stats["unparsed"] += 1
            continue
        if not isinstance(data, dict):
            stats["unparsed"] += 1
            continue
        try:
            d = date.fromisoformat(data["date"]) if data.get("date") else name_date
        except (ValueError, TypeError):
            stats["unparsed"] += 1
            continue

        cur = data.get("tdnet_available")
        if cur is False:
            stats["skipped"] += 1
            continue  # 取り下げ確定 → 不変

        age = (today - d).days
        if age <= 0:
            new_val = True
        elif age > max_probe_days:
            new_val = False
        else:
            cand = [it for it in data.get("items", []) if (it.get("pdf_url") or "")]
            results = []
            for i in _sample_indices(len(cand), samples):
                pid = pdf_id(cand[i].get("pdf_url", ""))
                if not pid:
                    continue
                results.append(_probe(session, TDNET_PDF_BASE + pid + ".pdf"))
                if throttle:
                    time.sleep(throttle)
            if "alive" in results:
                new_val = True
            elif results and all(r == "dead" for r in results):
                new_val = False
            else:
                new_val = cur if cur is not None else True  # 不明は据え置き

        if new_val != cur:
            data["tdnet_available"] = new_val
            write_json_atomic(fp, data)
            stats["changed"] += 1
        stats["alive" if new_val else "dead"] += 1

    return stats


def _status_report(data_dir: str) -> None:
    """ネットワークを使わず、各 JSON の退避状況（URL ホスト別）を集計表示する。"""
    grand = {"archived": 0, "tdnet": 0, "expired": 0, "none": 0}
    for _d, fp in iter_daily_files(data_dir):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"{os.path.basename(fp)[:-5]}  ! unreadable ({type(e).__name__})")
            continue
        c = {"archived": 0, "tdnet": 0, "expired": 0, "none": 0}
        for it in data.get("items", []):
            url = it.get("pdf_url", "") or ""
            if ARCHIVE_URL_MARKER in url:
                c["archived"] += 1
            elif it.get("pdf_expired"):
                c["expired"] += 1
            elif TDNET_HOST in url:
                c["tdnet"] += 1
            else:
                c["none"] += 1
        for k in grand:
            grand[k] += c[k]
        print(f"{os.path.basename(fp)[:-5]}  archived={c['archived']:4d} "
              f"tdnet={c['tdnet']:4d} expired={c['expired']:4d} none={c['none']:3d}")
    print(f"\nTOTAL  archived={grand['archived']} tdnet={grand['tdnet']} "
          f"expired={grand['expired']} none={grand['none']}")


if __name__ == "__main__":
    # 使い方:
    #   python pdf_archive.py <data_dir>                    # 退避状況の集計のみ（ネット不要）
    #   python pdf_archive.py <path/to/date.json>           # その日を退避（gh 認証必要）
    #   python pdf_archive.py --cleanup [YYYY-MM-DD] [--dry-run]
    #       cutoff より前(=保持外)の Release アセットを削除。日付省略時は今日-RETAIN_DAYS日。
    #   python pdf_archive.py --availability <data_dir>
    #       各日次 JSON の tdnet_available を実応答で更新（gh 不要・ネット必要）。
    if len(sys.argv) < 2:
        print("Usage: python pdf_archive.py <data_dir | date.json | "
              "--cleanup [YYYY-MM-DD] [--dry-run] | --availability <data_dir>>")
        sys.exit(1)

    if sys.argv[1] == "--availability":
        if len(sys.argv) < 3:
            print("Usage: python pdf_archive.py --availability <data_dir>")
            sys.exit(1)
        print(refresh_tdnet_availability(sys.argv[2]))
        sys.exit(0)

    if sys.argv[1] == "--cleanup":
        rest = sys.argv[2:]
        dry = "--dry-run" in rest
        rest = [a for a in rest if a != "--dry-run"]
        cutoff = date.fromisoformat(rest[0]) if rest else (date.today() - timedelta(days=RETAIN_DAYS))
        if not gh_available():
            print("gh CLI not found / not authenticated.")
            sys.exit(1)
        print(f"cutoff={cutoff} (keep >= cutoff), dry_run={dry}")
        print(cleanup_expired_assets(cutoff_date=cutoff, dry_run=dry))
        sys.exit(0)

    target = sys.argv[1]
    if os.path.isdir(target):
        _status_report(target)
    else:
        if not gh_available():
            print("gh CLI not found / not authenticated.")
            sys.exit(1)
        print(mirror_json_file(target))
