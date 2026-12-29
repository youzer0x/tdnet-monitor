"""tdnet_scraper.py の単体テスト（ネット非接触）。

一覧ページの解析（parse_list_page / parse_total_count）は TDnet の実ページと同じ構造の最小 HTML で、
ページ送り・再試行（fetch_disclosures）は get / sleep を差し替えて検証する。
"""
from datetime import date

import requests

import pdf_archive
import tdnet_scraper as ts

D = date(2026, 12, 29)


def _row(time, code, name, title_cell):
    return f"""<tr>
<td class="oddnew-L kjTime" noWrap>{time}</td>
<td class="oddnew-M kjCode" noWrap>{code}</td>
<td class="oddnew-M kjName" noWrap>{name}</td>
<td class="oddnew-M kjTitle" align="left">{title_cell}</td>
<td class="oddnew-M kjXbrl" noWrap align="center"> </td>
<td class="oddnew-M kjPlace" noWrap align="left">東                           </td>
<td class="oddnew-R kjHistroy" align="left">　　　　　</td>
</tr>"""


def _page(rows, total=None):
    summary = f'<div class="kaijiSum">1～{len(rows)}件&nbsp;/&nbsp;全{total}件</div>' if total is not None else ""
    return f"""<html><body>
{summary}
<table id="list-head"><tr>
<td noWrap align="center" class="header-L">時刻</td><td class="header-M">コード</td>
<td class="header-M">会社名</td><td class="header-M">表題</td>
</tr></table>
<div id="main-list"><table id="main-list-table">
{''.join(rows)}
</table></div></body></html>"""


def _link(href, title):
    return f'<a href="{href}" target="_blank">{title}</a>'


class _Resp:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text
        self.encoding = None


class _Get:
    """URL の並びに応じて応答を返す get の代役。応答が例外ならその場で送出する。"""
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _no_sleep(_seconds):
    raise AssertionError("must not sleep")


# ── parse_list_page ─────────────────────────────────────────
def test_parse_list_page_extracts_fields_and_normalizes_code():
    html = _page([
        _row("18:00", "30930", "トレファク               ", _link("140120261229504936.pdf", "不正アクセスに関するお知らせ")),
        _row("17:00", "158A0", "Ｐ－エクセリ       ", _link("140120261229504900.pdf", "新株予約権の発行")),
    ])
    assert ts.parse_list_page(html) == [
        ts.Disclosure(time="18:00", code="3093", company_name="トレファク",
                      title="不正アクセスに関するお知らせ",
                      pdf_url="https://www.release.tdnet.info/inbs/140120261229504936.pdf"),
        ts.Disclosure(time="17:00", code="158A", company_name="Ｐ－エクセリ",       # 英字コード（末尾の予約桁 0 を外す）
                      title="新株予約権の発行",
                      pdf_url="https://www.release.tdnet.info/inbs/140120261229504900.pdf"),
    ]


def test_parse_list_page_resolves_link_forms_and_missing_link():
    html = _page([
        _row("09:00", "72030", "トヨタ", _link("/inbs/a.pdf", "ルート相対")),
        _row("09:01", "67580", "ソニーＧ", _link("https://example.com/b.pdf", "絶対URL")),
        _row("09:02", "99840", "ＳＢＧ", "リンクなしの表題"),
    ])
    out = ts.parse_list_page(html)
    assert [d.pdf_url for d in out] == [
        "https://www.release.tdnet.info/inbs/a.pdf", "https://example.com/b.pdf", ""]
    assert out[2].title == "リンクなしの表題"


def test_parse_list_page_skips_header_and_malformed_rows():
    html = _page([
        _row("時刻", "72030", "トヨタ", _link("a.pdf", "時刻が不正")),
        _row("09:00", "----", "不明", _link("b.pdf", "コードに数字なし")),
        "<tr><td>09:00</td><td>72030</td></tr>",                       # 列不足
        _row("09:05", "72030", "トヨタ", _link("c.pdf", "有効")),
    ])
    assert [d.title for d in ts.parse_list_page(html)] == ["有効"]


def test_parse_list_page_empty_day():
    assert ts.parse_list_page(_page([])) == []


def test_parse_total_count():
    assert ts.parse_total_count(_page([_row("09:00", "72030", "トヨタ", "T")], total=59)) == 59
    assert ts.parse_total_count("<html></html>") is None


def test_tdnet_base_matches_pdf_archive():
    # 記録時（スクレイパ）と再構成時（pdf_archive.TDNET_PDF_BASE）で同じ URL になること
    assert pdf_archive.TDNET_PDF_BASE == ts.TDNET_BASE + "/"
    assert ts._pdf_url("140120261229504936.pdf") == pdf_archive.TDNET_PDF_BASE + "140120261229504936.pdf"


# ── fetch_disclosures（ページ送り・再試行）──────────────────
def _p(n, total=None):
    """n 件入りのページ。"""
    return _page([_row("09:00", "72030", "トヨタ", _link(f"{i}.pdf", f"開示{i}")) for i in range(n)], total=total)


def test_fetch_disclosures_follows_pages_until_404():
    get = _Get([_Resp(200, _p(2, total=3)), _Resp(200, _p(1, total=3)), _Resp(404)])
    out = ts.fetch_disclosures(D, get=get, sleep=_no_sleep)
    assert len(out) == 3
    assert get.urls == [f"https://www.release.tdnet.info/inbs/I_list_00{n}_20261229.html" for n in (1, 2, 3)]


def test_fetch_disclosures_first_page_404_or_empty_returns_nothing():
    assert ts.fetch_disclosures(D, get=_Get([_Resp(404)]), sleep=_no_sleep) == []
    # 休場日は 200 で空の一覧が返る
    assert ts.fetch_disclosures(D, get=_Get([_Resp(200, _page([]))]), sleep=_no_sleep) == []


def test_fetch_disclosures_retries_transient_errors_then_continues():
    sleeps = []
    get = _Get([_Resp(503), requests.ConnectionError("reset"), _Resp(200, _p(2)), _Resp(404)])
    out = ts.fetch_disclosures(D, get=get, sleep=sleeps.append)
    assert len(out) == 2
    assert get.urls[:3] == [get.urls[0]] * 3                # 同じページを取り直している
    assert sleeps == [ts.FETCH_BACKOFF, ts.FETCH_BACKOFF * 2]


def test_fetch_disclosures_returns_partial_when_later_page_keeps_failing():
    # 2ページ目が最後まで取れない → 1ページ目（直近の開示）は返す。5xx を「最終ページ」と誤認しない
    get = _Get([_Resp(200, _p(2, total=150))] + [_Resp(500)] * ts.FETCH_ATTEMPTS)
    out = ts.fetch_disclosures(D, get=get, sleep=lambda s: None)
    assert len(out) == 2
    assert len(get.urls) == 1 + ts.FETCH_ATTEMPTS
    assert get.responses == []                              # 3ページ目へは進まない


def test_fetch_disclosures_stops_at_page_limit(monkeypatch):
    monkeypatch.setattr(ts, "MAX_PAGES", 3)
    get = _Get([_Resp(200, _p(1))] * 5)                     # いつまでも中身が返るサイトでも止まる
    assert len(ts.fetch_disclosures(D, get=get, sleep=_no_sleep)) == 3
    assert len(get.urls) == 3
