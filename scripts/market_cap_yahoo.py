# vendored-from: market-scripts-common — このファイルは共有リポジトリの正本のコピーです。
# 消費リポジトリでは編集禁止。変更は market-scripts-common で行い sync.py で配布すること。
"""時価総額データの取得 (Yahoo Finance JP)

J-Quants valuation API の MktCap が無い新規上場銘柄 (最初の決算短信前) 用のフォールバック。
HTMLスクレイプで「時価総額」値を取得する。

正本は market-scripts-common。tdnet-monitor を含む各消費リポへは
sync.py で配布する。bs4/lxml が無い環境では正規表現のみで
フォールバック動作する（_parse_yahoo_market_cap_text を直接ページテキストに適用）。
"""

import re
import time
import requests

try:
    from bs4 import BeautifulSoup
    _HAS_BS4 = True
except ImportError:
    _HAS_BS4 = False


_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

# ページ全体テキストから「時価総額 <数値> <単位>」を拾う。単位は 兆（＋億）／億／百万。
_TEXT_RE = re.compile(r"時価総額[^\d]{0,30}?([\d,.]+)\s*(兆|億|百万)(?:\s*([\d,.]+)\s*億)?")


def fetch_market_cap_yahoo(code: str) -> float | None:
    """1銘柄の時価総額を Yahoo Finance JP から取得 (億円単位)。

    失敗時は None を返す (例外は内部で握り潰す)。取得・解析に失敗したら 2 秒待って
    1 回だけ再試行する。
    """
    url = f"https://finance.yahoo.co.jp/quote/{code}.T"

    for attempt in (1, 2):
        try:
            val = _fetch_once(url)
        except Exception:
            val = None
        if val:
            return val
        if attempt == 1:
            time.sleep(2.0)
    return None


def _fetch_once(url: str) -> float | None:
    """ページを 1 回取得して時価総額（億円）を返す。HTTP 200 以外・値が拾えない場合は None。"""
    resp = requests.get(url, headers=_HEADERS, timeout=15)
    if resp.status_code != 200:
        return None
    resp.encoding = "utf-8"

    if _HAS_BS4:
        soup = BeautifulSoup(resp.text, "html.parser")
        # 方法1: 「時価総額」見出しと対になる値セル
        val = _extract_from_soup(soup)
        if val:
            return val
        text = soup.get_text()
    else:
        text = re.sub(r"<[^>]+>", " ", resp.text)

    # 方法2: ページ全体テキストから正規表現
    return _parse_yahoo_market_cap_text(text)


def _extract_from_soup(soup) -> float | None:
    """「時価総額」を含む見出し（dt/th/span）に対応する値セルから時価総額（億円）を取る。

    dt は対になる dd、th は対になる td を値とみなす。旧実装は一律に「次の dd/td/span」を
    見ていたため、<dt>時価総額<span>…</span></dt> のように見出し内に span があると
    見出し自身を値として拾い、常に不成立になっていた。
    """
    for tag in soup.find_all(["dt", "th", "span"]):
        if "時価総額" not in tag.get_text(strip=True):
            continue
        targets = {"dt": ["dd"], "th": ["td"]}.get(tag.name, ["dd", "td", "span"])
        sib = tag.find_next(targets)
        if sib:
            val = _parse_yahoo_market_cap(sib.get_text(strip=True))
            if val:
                return val
    return None


def _to_float(s: str | None) -> float | None:
    """カンマ区切りの数値文字列を float に。数値として読めなければ None（例外にしない）。"""
    try:
        return float(s.replace(",", ""))
    except (AttributeError, ValueError):
        return None


def _parse_yahoo_market_cap(text: str) -> float | None:
    """時価総額表記をパースして億円単位で返す。
    Yahoo は通常「百万円」「億円」「兆円」表記。"""
    t = text.replace(",", "").replace(" ", "").replace("　", "").strip()

    m = re.search(r"([\d.]+)\s*兆\s*([\d.]*)\s*億?", t)
    if m:
        cho = _to_float(m.group(1))
        oku = _to_float(m.group(2)) if m.group(2) else 0
        if cho is not None and oku is not None:
            return round(cho * 10000 + oku, 1)
        return None

    m = re.search(r"([\d.]+)\s*億", t)
    if m:
        oku = _to_float(m.group(1))
        return round(oku, 1) if oku is not None else None

    m = re.search(r"([\d.]+)\s*百万", t)
    if m:
        million = _to_float(m.group(1))
        return round(million / 100, 1) if million is not None else None

    return None


def _parse_yahoo_market_cap_text(text: str) -> float | None:
    """ページ全体テキストから抽出する。

    本文中で最初に現れる「時価総額 <数値> <単位>」を採用する（指標欄はページ上部にある）。
    旧実装は単位ごとに全文を検索し 兆 → 億 → 百万 の順で採用していたため、指標欄が
    百万円表記でも、後方のニュース見出し等に「時価総額1兆円」があるとそちらを拾い得た。
    数値として読めない一致は飛ばして次の一致を見る。
    """
    for m in _TEXT_RE.finditer(text):
        v1 = _to_float(m.group(1))
        if v1 is None:
            continue
        unit = m.group(2)
        if unit == "兆":
            v2 = _to_float(m.group(3)) if m.group(3) else 0
            if v2 is None:
                continue
            return round(v1 * 10000 + v2, 1)
        if unit == "億":
            return round(v1, 1)
        return round(v1 / 100, 1)
    return None
