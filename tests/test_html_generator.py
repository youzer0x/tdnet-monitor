"""html_generator.py の書式・変換関数の単体テスト（純粋変換・ネット非接触）。"""
import re
from datetime import date

import daily_store
import pdf_archive
from html_generator import (
    _format_market_cap, prepare_display_items, generate_email_html, DisplayItem,
    generate_pages_html,
)


class _D:
    """prepare_display_items 用の最小開示オブジェクト。"""
    def __init__(self, code, time, title="開示", pdf="https://x/a.pdf"):
        self.code = code
        self.company_name = "会社" + code
        self.time = time
        self.title = title
        self.pdf_url = pdf


# ── _format_market_cap ───────────────────────────────────────
def test_format_market_cap():
    assert _format_market_cap(12000) == "1.2兆円"      # 1兆以上
    assert _format_market_cap(1500) == "1,500億円"     # 1億以上はカンマ・整数
    assert _format_market_cap(0.5) == "0.5億円"        # 1億未満は小数1桁


# ── prepare_display_items（join＋ソート）──────────────────────
def test_prepare_display_items_joins_and_sorts_by_mcap_desc():
    disclosures = [_D("6758", "10:00"), _D("7203", "09:30"), _D("9999", "11:00")]
    caps = {"7203": 400000, "6758": 600000}   # 9999 は時価総額なし → 0 扱い
    items = prepare_display_items(disclosures, caps)
    # 時価総額降順 → コード昇順 → 時刻昇順
    assert [it.code for it in items] == ["6758", "7203", "9999"]
    assert items[0].market_cap == 600000
    assert items[-1].market_cap == 0


# ── generate_email_html ──────────────────────────────────────
def _items(n):
    return [DisplayItem(code=f"700{i}", company_name=f"テスト銘柄{i}",
                        market_cap=1000 * (n - i), time=f"09:{i:02d}",
                        title=f"開示{i}", pdf_url=f"https://x/{i}.pdf")
            for i in range(n)]


def test_generate_email_html_contains_names_and_link():
    html = generate_email_html(_items(3), date(2026, 7, 3), "https://example.github.io/x/")
    assert "テスト銘柄0" in html and "テスト銘柄2" in html
    assert "https://example.github.io/x/" in html


def test_generate_email_html_respects_max_items():
    html = generate_email_html(_items(5), date(2026, 7, 3), "https://x/", max_items=2)
    # max_items=2 → 先頭2件のみ描画（時価総額降順で 7000/7001）、以降は出ない
    assert "テスト銘柄0" in html and "テスト銘柄1" in html
    assert "テスト銘柄2" not in html and "テスト銘柄4" not in html


def test_generate_email_html_handles_empty():
    html = generate_email_html([], date(2026, 7, 3), "https://x/")
    assert isinstance(html, str) and len(html) > 0


# ── generate_pages_html（ナイトモード）──────────────────────────
def _dark_block(html):
    """prefers-color-scheme: dark の @media 内 :root 宣言を取り出す。"""
    m = re.search(r"@media \(prefers-color-scheme: dark\)\s*\{\s*:root\s*\{([^}]*)\}", html)
    assert m, "ダーク用の @media :root ブロックが無い"
    return m.group(1)


def test_generate_pages_html_declares_color_scheme():
    html = generate_pages_html([])
    assert '<meta name="color-scheme" content="light dark">' in html
    assert "color-scheme: light dark;" in html


def test_generate_pages_html_dark_overrides_core_tokens():
    block = _dark_block(generate_pages_html([]))
    for token in ("--bg:", "--card:", "--text:", "--text-sub:", "--border:", "--link:"):
        assert token in block, token


def test_generate_pages_html_keeps_core_elements():
    html = generate_pages_html(["2026-07-03"])
    assert 'id="dateSelect"' in html
    assert "data/manifest.json" in html


# ── メール本文のエスケープ ──────────────────────────────────
def test_generate_email_html_escapes_text_and_attributes():
    item = DisplayItem(code="7203", company_name="AT&T <Japan>", market_cap=100, time="09:00",
                       title='M&A に関する<重要>なお知らせ "速報"',
                       pdf_url="https://x/a.pdf?x=1&y=2")
    html = generate_email_html([item], date(2026, 7, 3), "https://example.github.io/x/?a=1&b=2")
    assert "M&amp;A に関する&lt;重要&gt;なお知らせ &quot;速報&quot;" in html
    assert "AT&amp;T &lt;Japan&gt;" in html
    assert 'href="https://x/a.pdf?x=1&amp;y=2"' in html
    assert 'href="https://example.github.io/x/?a=1&amp;b=2"' in html
    # 生の文字列がタグとして混入していない
    assert "<重要>" not in html and "<Japan>" not in html


def test_generate_email_html_without_pdf_url_has_no_link():
    item = DisplayItem(code="7203", company_name="トヨタ", market_cap=0, time="09:00",
                       title="リンクなし", pdf_url="")
    html = generate_email_html([item], date(2026, 7, 3), "https://x/")
    assert "リンクなし" in html and "<a href=\"\"" not in html
    assert "—" in html                                   # 時価総額なしの表示


# ── generate_pages_html（定数の一致・読み込み手順）────────────
def test_generate_pages_html_footer_uses_retention_days():
    html = generate_pages_html([])
    assert f"直近{daily_store.RETAIN_DAYS}日分を保持" in html
    assert "__RETAIN_DAYS__" not in html


def test_generate_pages_html_tdnet_base_matches_python_side():
    # ページ側の JS とサーバ側（pdf_archive）で原本 URL の組み立てが一致すること
    assert f"const TDNET_PDF_BASE = '{pdf_archive.TDNET_PDF_BASE}';" in generate_pages_html([])


def test_generate_pages_html_resets_filter_before_rendering_new_date():
    html = generate_pages_html([])
    body = html[html.index("async function loadDate"):html.index("function setSortMode")]
    clear = body.index("document.getElementById('filterInput').value = ''")
    render = body.index("applyFilterAndSort()")
    # 入力欄を空にしてから絞り込む（逆順だと、表だけ前の日付の条件で絞られたままになる）
    assert clear < render
    # 読み込み中に別の日付が選ばれたら、古い応答では描画しない
    assert "if (seq !== loadSeq) return;" in body
