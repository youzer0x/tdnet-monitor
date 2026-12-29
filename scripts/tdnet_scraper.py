"""TDnet 適時開示情報のスクレイピング"""

import re
import time
from dataclasses import dataclass
from datetime import date

import requests
from bs4 import BeautifulSoup

TDNET_ORIGIN = "https://www.release.tdnet.info"
# 一覧ページ・PDF の置き場。PDF の URL はここからの相対パス（pdf_archive.TDNET_PDF_BASE と一致させる）。
TDNET_BASE = TDNET_ORIGIN + "/inbs"

# 1ページ100件。暴走防止の上限（決算ピーク日でも数十ページ）。
MAX_PAGES = 100
# 1ページあたりの試行回数と、失敗後の待機（秒）。
FETCH_ATTEMPTS = 3
FETCH_BACKOFF = 2.0
FETCH_TIMEOUT = 30

_TIME_RE = re.compile(r"^\d{2}:\d{2}$")
# 数字4桁 (例: 7203) または英字混在4桁 (例: 464A)。TDnet は末尾に予約桁 0 を付けた5桁で
# 表記するため、先頭4桁だけを取る (例: 464A0 → 464A)。
_CODE_RE = re.compile(r"^([\dA-Z]{3,4})")
# 「1～59件 / 全59件」の全件数
_TOTAL_RE = re.compile(r"全\s*(\d+)\s*件")


@dataclass
class Disclosure:
    """適時開示情報1件を表すデータクラス"""
    time: str           # 開示時刻 (HH:MM)
    code: str           # 証券コード (4桁)
    company_name: str   # 会社名
    title: str          # 開示タイトル
    pdf_url: str        # PDF の URL


class TdnetFetchError(RuntimeError):
    """一覧ページを再試行しても取得できなかった。"""


def _pdf_url(href: str) -> str:
    """一覧ページ内のリンクを絶対 URL にする。"""
    if not href:
        return ""
    if href.startswith("/"):
        return f"{TDNET_ORIGIN}{href}"
    if href.startswith("http"):
        return href
    return f"{TDNET_BASE}/{href}"


def parse_list_page(html: str) -> list[Disclosure]:
    """一覧ページの HTML から開示を取り出す（純粋関数。ページ内の並びのまま）。"""
    soup = BeautifulSoup(html, "lxml")
    disclosures: list[Disclosure] = []
    for row in soup.select("table tr"):
        cells = row.select("td")
        if len(cells) < 4:
            continue

        time_text = cells[0].get_text(strip=True)
        if not _TIME_RE.match(time_text):
            continue

        code_match = _CODE_RE.match(cells[1].get_text(strip=True))
        if not code_match:
            continue
        code = code_match.group(1)
        # 最低限の検証: 少なくとも1つの数字を含むこと
        if not any(c.isdigit() for c in code):
            continue

        title_cell = cells[3]
        link_tag = title_cell.select_one("a")
        if link_tag:
            title = link_tag.get_text(strip=True)
            pdf_url = _pdf_url(link_tag.get("href") or "")
        else:
            title = title_cell.get_text(strip=True)
            pdf_url = ""

        disclosures.append(Disclosure(
            time=time_text,
            code=code,
            company_name=cells[2].get_text(strip=True),
            title=title,
            pdf_url=pdf_url,
        ))
    return disclosures


def parse_total_count(html: str) -> int | None:
    """一覧ページの件数表示（「全59件」）から、その日の全件数を取り出す。無ければ None。"""
    m = _TOTAL_RE.search(html)
    return int(m.group(1)) if m else None


def _fetch_page(url: str, get, sleep) -> str | None:
    """一覧の1ページを取得して本文を返す。ページが存在しない（404）なら None。

    404 は「最終ページの次」を意味する正常な終端。それ以外の失敗（通信エラー・5xx 等）は
    FETCH_ATTEMPTS 回まで再試行し、それでも取れなければ TdnetFetchError。
    """
    last = ""
    for attempt in range(FETCH_ATTEMPTS):
        try:
            resp = get(url, timeout=FETCH_TIMEOUT)
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        else:
            if resp.status_code == 200:
                resp.encoding = "utf-8"
                return resp.text
            if resp.status_code == 404:
                return None
            last = f"HTTP {resp.status_code}"
        if attempt < FETCH_ATTEMPTS - 1:
            print(f"  Warning: {last}; retrying ({attempt + 1}/{FETCH_ATTEMPTS - 1})")
            sleep(FETCH_BACKOFF * (attempt + 1))
    raise TdnetFetchError(last)


def fetch_disclosures(target_date: date | None = None, get=None, sleep=None) -> list[Disclosure]:
    """
    TDnet から指定日の適時開示一覧を取得する。
    target_date が None の場合は当日。get / sleep はテスト用の差し替え口（省略時は requests.get / time.sleep）。

    TDnet の一覧ページ URL 形式:
      https://www.release.tdnet.info/inbs/I_list_001_YYYYMMDD.html
    ページネーション:
      I_list_001_..., I_list_002_..., ...（1ページ100件・新しい順。最終ページの次は 404）

    途中のページが再試行しても取れなかった場合は、そこまでに取れた分を返す（WARNING を出す）。
    一覧は新しい順なので、取れた分は直近の開示であり、残りは次回の実行が未記録分として拾う。
    """
    if target_date is None:
        target_date = date.today()
    get = get or requests.get
    sleep = sleep or time.sleep

    date_str = target_date.strftime("%Y%m%d")
    disclosures: list[Disclosure] = []
    declared_total: int | None = None

    for page in range(1, MAX_PAGES + 1):
        url = f"{TDNET_BASE}/I_list_{page:03d}_{date_str}.html"
        print(f"  Fetching: {url}")
        try:
            html = _fetch_page(url, get, sleep)
        except TdnetFetchError as e:
            print(f"  WARNING: page {page} could not be fetched ({e}); result is incomplete")
            break
        if html is None:
            break  # 最終ページの次

        rows = parse_list_page(html)
        if not rows:
            break  # 開示の無い日・空ページ
        if declared_total is None:
            declared_total = parse_total_count(html)
        disclosures.extend(rows)
    else:
        print(f"  WARNING: stopped at page limit ({MAX_PAGES}); result may be incomplete")

    print(f"  Total disclosures fetched: {len(disclosures)}")
    if declared_total is not None and len(disclosures) < declared_total:
        print(f"  WARNING: TDnet lists {declared_total} disclosures but only "
              f"{len(disclosures)} were fetched")
    return disclosures
