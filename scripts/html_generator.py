"""GitHub Pages 用 HTML および メール本文 HTML の生成"""

from datetime import date
from dataclasses import dataclass
from html import escape

from daily_store import RETAIN_DAYS


@dataclass
class DisplayItem:
    """表示用の開示情報（時価総額でソート済み）"""
    code: str
    company_name: str
    market_cap: float      # 億円
    time: str
    title: str
    pdf_url: str


def _format_market_cap(value: float) -> str:
    """時価総額を読みやすい形式にフォーマット"""
    if value >= 10000:
        return f"{value/10000:.1f}兆円"
    elif value >= 1:
        return f"{value:,.0f}億円"
    else:
        return f"{value:.1f}億円"


def _esc(value) -> str:
    """HTML の本文・属性値に埋め込む文字列をエスケープする。

    開示タイトルや会社名には `&`（M&A、S&P）や `<` `>` が含まれることがあり、そのまま
    埋め込むとメールの表示が崩れる（`<` 以降がタグとして飲み込まれる）。
    """
    return escape(str(value), quote=True)


def prepare_display_items(
    disclosures: list,
    market_caps: dict[str, float],
) -> list[DisplayItem]:
    """開示情報を表示用に変換・ソートする"""
    items = []
    for d in disclosures:
        items.append(DisplayItem(
            code=d.code,
            company_name=d.company_name,
            market_cap=market_caps.get(d.code, 0),
            time=d.time,
            title=d.title,
            pdf_url=d.pdf_url,
        ))
    items.sort(key=lambda x: (-x.market_cap, x.code, x.time))
    return items


def _email_table_html(items: list[DisplayItem], max_items: int | None = None) -> str:
    """メール用 HTML（PC: テーブル / スマホ: カード型）

    Gmailアプリは display:flex を十分にサポートしないため、
    テーブルベースで2種類のレイアウトを出し分ける。
    - pc-row: 横並びテーブル行（モバイルで非表示）
    - sp-card: カード型（PCで非表示）
    """
    display = items[:max_items] if max_items else items
    rows = []
    for item in display:
        mcap_str = _format_market_cap(item.market_cap) if item.market_cap > 0 else "—"
        code, company, time_str, title = (_esc(item.code), _esc(item.company_name),
                                          _esc(item.time), _esc(item.title))
        title_html = (
            f'<a href="{_esc(item.pdf_url)}" target="_blank" '
            f'style="color:#1a73e8;text-decoration:none;">{title}</a>'
            if item.pdf_url else title
        )
        # PC版: 通常のテーブル行
        rows.append(f"""<tr class="pc-row">
          <td style="padding:6px 10px;border-bottom:1px solid #e0e0e0;font-family:monospace;white-space:nowrap;">{code}</td>
          <td style="padding:6px 10px;border-bottom:1px solid #e0e0e0;white-space:nowrap;">{company}</td>
          <td style="padding:6px 10px;border-bottom:1px solid #e0e0e0;text-align:right;white-space:nowrap;">{mcap_str}</td>
          <td style="padding:6px 10px;border-bottom:1px solid #e0e0e0;font-family:monospace;white-space:nowrap;">{time_str}</td>
          <td style="padding:6px 10px;border-bottom:1px solid #e0e0e0;">{title_html}</td>
        </tr>""")
        # スマホ版: カード型（1行に4項目 + 中央スペーサー + 2行目に開示内容）
        rows.append(f"""<tr class="sp-card">
          <td colspan="5" style="padding:0;border-bottom:1px solid #e8e8e8;">
            <table width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
              <td style="padding:10px 2px 2px 8px;font-family:monospace;font-size:12px;color:#555;white-space:nowrap;">{code}</td>
              <td style="padding:10px 2px 2px 4px;font-size:12px;font-weight:600;white-space:nowrap;">{company}</td>
              <td style="padding:0;width:100%;"></td>
              <td style="padding:10px 2px 2px 2px;font-size:11px;color:#888;text-align:right;white-space:nowrap;">{mcap_str}</td>
              <td style="padding:10px 8px 2px 4px;font-family:monospace;font-size:11px;color:#888;text-align:right;white-space:nowrap;">{time_str}</td>
            </tr><tr>
              <td colspan="5" style="padding:2px 8px 10px;font-size:13px;line-height:1.5;">{title_html}</td>
            </tr></table>
          </td>
        </tr>""")
    return "\n".join(rows)


def generate_email_html(
    items: list[DisplayItem],
    target_date: date,
    pages_url: str,
    max_items: int | None = 30,
    subject_suffix: str = "",
) -> str:
    """Gmail 通知用の HTML を生成する"""
    date_str = target_date.strftime("%Y年%m月%d日")
    total_count = len(items)
    company_count = len(set(item.code for item in items))
    table_rows = _email_table_html(items, max_items=max_items)
    truncated = max_items is not None and total_count > max_items
    subtitle = _esc(f"{date_str}{subject_suffix}｜{company_count}社・{total_count}件")
    pages_url = _esc(pages_url)

    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    @media screen and (max-width: 600px) {{
      .pc-row {{ display: none !important; }}
      .pc-header {{ display: none !important; }}
    }}
    @media screen and (min-width: 601px) {{
      .sp-card {{ display: none !important; }}
    }}
  </style>
</head>
<body style="font-family:'Helvetica Neue',Arial,'Hiragino Sans',sans-serif;color:#333;margin:0;padding:0;background:#f5f5f5;">
  <div style="max-width:960px;margin:20px auto;background:#fff;border-radius:8px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,0.1);">
    <div style="background:#1a237e;color:#fff;padding:20px 24px;">
      <h1 style="margin:0;font-size:20px;font-weight:600;">📋 適時開示モニター</h1>
      <p style="margin:6px 0 0;font-size:14px;opacity:0.9;">{subtitle}</p>
    </div>
    <div style="padding:16px 24px;">
      <div style="margin:0 0 16px;text-align:center;">
        <a href="{pages_url}" target="_blank"
           style="display:inline-block;background:#1a237e;color:#fff;padding:10px 28px;border-radius:6px;text-decoration:none;font-size:14px;font-weight:500;">
          全件を表示 →
        </a>
      </div>
      <table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:13px;">
        <thead>
          <tr class="pc-header" style="background:#f8f9fa;">
            <th style="padding:8px 10px;text-align:left;border-bottom:2px solid #1a237e;white-space:nowrap;">コード</th>
            <th style="padding:8px 10px;text-align:left;border-bottom:2px solid #1a237e;white-space:nowrap;">会社名</th>
            <th style="padding:8px 10px;text-align:right;border-bottom:2px solid #1a237e;white-space:nowrap;">時価総額</th>
            <th style="padding:8px 10px;text-align:left;border-bottom:2px solid #1a237e;white-space:nowrap;">時刻</th>
            <th style="padding:8px 10px;text-align:left;border-bottom:2px solid #1a237e;">開示内容</th>
          </tr>
        </thead>
        <tbody>
{table_rows}
        </tbody>
      </table>
      {"<p style='margin:16px 0 0;font-size:13px;color:#666;'>※ 上位" + str(max_items) + "件を表示。</p>" if truncated else ""}
      <div style="margin:16px 0 0;text-align:center;">
        <a href="{pages_url}" target="_blank"
           style="display:inline-block;background:#1a237e;color:#fff;padding:10px 28px;border-radius:6px;text-decoration:none;font-size:14px;font-weight:500;">
          全件を表示 →
        </a>
      </div>
    </div>
    <div style="background:#f8f9fa;padding:12px 24px;font-size:11px;color:#999;text-align:center;">
      TDnet 適時開示モニター｜GitHub Actions 自動送信
    </div>
  </div>
</body>
</html>"""


def generate_pages_html(available_dates: list[str]) -> str:
    """GitHub Pages 用の日付選択式 HTML を生成する。

    日付一覧はページ側が data/manifest.json から読むため、available_dates は使わない
    （呼び出し側の互換のために残している）。
    """
    return _PAGES_TEMPLATE.replace("__RETAIN_DAYS__", str(RETAIN_DAYS))


_PAGES_TEMPLATE = """<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#1a237e" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#0d1442" media="(prefers-color-scheme: dark)">
  <title>適時開示モニター</title>
  <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f0f2f5;
      --card: #ffffff;
      --primary: #1a237e;
      --primary-light: #3949ab;
      --header-from: #1a237e;
      --header-to: #3949ab;
      --accent: #ff6d00;
      --text: #263238;
      --text-sub: #78909c;
      --border: #e0e4e8;
      --hover: #f5f7ff;
      --thead-bg: #f8f9fc;
      --link: #3949ab;
      --emph: #1a237e;
      --visited: #b0b8c0;
      --visited-hover: #90979e;
      --muted: #9aa0a6;
      --shadow: 0 2px 8px rgba(0,0,0,0.06);
    }
    /* ナイトモード（OS/ブラウザのダーク設定に追従） */
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #121418;
        --card: #1c1f26;
        --primary: #3949ab;
        --primary-light: #7986cb;
        --header-from: #0d1442;
        --header-to: #1a237e;
        --accent: #ffab40;
        --text: #e3e6ea;
        --text-sub: #9aa5b1;
        --border: #2c313a;
        --hover: #262c3a;
        --thead-bg: #22262e;
        --link: #8c9eff;
        --emph: #9fa8da;
        --visited: #6b7480;
        --visited-hover: #8a939e;
        --muted: #6b7480;
        --shadow: 0 2px 8px rgba(0,0,0,0.4);
      }
    }
    * { margin:0; padding:0; box-sizing:border-box; }
    body {
      font-family: 'Noto Sans JP', sans-serif;
      background: var(--bg); color: var(--text);
      line-height: 1.6;
    }

    /* ヘッダー */
    .header {
      background: linear-gradient(135deg, var(--header-from) 0%, var(--header-to) 100%);
      color: #fff; padding: 28px 32px 20px;
    }
    .header-inner {
      max-width: 1200px; margin: 0 auto;
      display: flex; align-items: center; justify-content: space-between;
      flex-wrap: wrap; gap: 16px;
    }
    .header h1 { font-size: 22px; font-weight: 700; letter-spacing: 0.02em; }
    .header-sub { font-size: 13px; opacity: 0.8; margin-top: 4px; }

    /* 日付セレクター */
    .date-selector {
      display: flex; align-items: center; gap: 10px;
    }
    .date-selector label {
      font-size: 13px; opacity: 0.9;
    }
    .date-selector select {
      padding: 7px 32px 7px 12px;
      font-size: 14px; font-family: 'JetBrains Mono', monospace;
      border: 1px solid rgba(255,255,255,0.3);
      border-radius: 6px;
      background: rgba(255,255,255,0.15);
      color: #fff;
      cursor: pointer;
      appearance: none;
      background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'%3E%3Cpath d='M2 4l4 4 4-4' stroke='white' stroke-width='1.5' fill='none'/%3E%3C/svg%3E");
      background-repeat: no-repeat;
      background-position: right 10px center;
    }
    .date-selector select:focus {
      outline: none;
      border-color: rgba(255,255,255,0.6);
      background-color: rgba(255,255,255,0.25);
    }
    .date-selector select option {
      background: var(--primary); color: #fff;
    }

    /* サマリー */
    .summary {
      max-width: 1200px; margin: 16px auto 0; padding: 0 16px;
      display: flex; gap: 12px; flex-wrap: wrap;
    }
    .summary-chip {
      background: var(--card); border-radius: 8px;
      padding: 8px 16px; font-size: 13px;
      box-shadow: var(--shadow);
      display: flex; align-items: center; gap: 6px;
    }
    .summary-chip .num {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 700; font-size: 16px; color: var(--emph);
    }

    /* メインカード */
    .container { max-width: 1200px; margin: 16px auto 24px; padding: 0 16px; }
    .card {
      background: var(--card); border-radius: 10px;
      box-shadow: var(--shadow); overflow: hidden;
    }

    /* ツールバー */
    .toolbar {
      padding: 12px 16px; border-bottom: 1px solid var(--border);
      display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
    }
    .toolbar input[type="text"] {
      padding: 7px 14px; border: 1px solid var(--border);
      border-radius: 6px; font-size: 13px; width: 280px;
      font-family: 'Noto Sans JP', sans-serif;
      background: var(--card); color: var(--text);
      transition: border-color 0.2s;
    }
    .toolbar input[type="text"]:focus {
      outline: none; border-color: var(--primary-light);
    }

    /* ソートタブ */
    .sort-tabs {
      display: flex; gap: 0; margin-left: 4px;
    }
    .sort-tab {
      padding: 5px 14px;
      font-size: 12px; font-family: 'Noto Sans JP', sans-serif;
      border: 1px solid var(--border);
      background: var(--card);
      cursor: pointer;
      color: var(--text-sub);
      transition: all 0.15s;
    }
    .sort-tab:first-child {
      border-radius: 4px 0 0 4px;
    }
    .sort-tab:last-child {
      border-radius: 0 4px 4px 0;
      border-left: none;
    }
    .sort-tab.active {
      background: var(--primary);
      color: #fff;
      border-color: var(--primary);
    }
    .sort-tab:hover:not(.active) {
      background: var(--hover);
    }

    /* テーブル */
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    thead th {
      padding: 10px 14px; text-align: left;
      background: var(--thead-bg); border-bottom: 2px solid var(--primary);
      font-weight: 500; font-size: 12px; color: var(--text-sub);
      text-transform: uppercase; letter-spacing: 0.05em;
      position: sticky; top: 0; z-index: 1;
      white-space: nowrap;
    }
    thead th.right { text-align: right; }
    tbody td {
      padding: 8px 14px; border-bottom: 1px solid var(--border);
      vertical-align: top;
    }
    tbody tr:hover td { background: var(--hover); }
    .code-cell {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 500; white-space: nowrap;
    }
    .company-cell { white-space: nowrap; }
    .mcap-cell {
      text-align: right; white-space: nowrap;
      font-family: 'JetBrains Mono', monospace; font-size: 12px;
    }
    .time-cell {
      font-family: 'JetBrains Mono', monospace;
      white-space: nowrap; color: var(--text-sub);
    }
    .title-cell a {
      color: var(--link); text-decoration: none;
      transition: color 0.15s;
    }
    .title-cell a:hover { color: var(--accent); text-decoration: underline; }
    .title-cell a.visited {
      color: var(--visited);
    }
    .title-cell a.visited:hover { color: var(--visited-hover); }
    .pdf-expired {
      color: var(--muted); font-size: 0.8em; margin-left: 6px; white-space: nowrap;
    }

    /* ページネーション */
    .pagination {
      display: flex; align-items: center; justify-content: center;
      gap: 4px; padding: 12px 16px;
      border-bottom: 1px solid var(--border);
    }
    .pagination button {
      padding: 5px 12px; border: 1px solid var(--border);
      border-radius: 4px; background: var(--card);
      font-size: 13px; font-family: 'Noto Sans JP', sans-serif;
      cursor: pointer; color: var(--text);
      transition: all 0.15s;
    }
    .pagination button:hover:not(:disabled) {
      background: var(--hover); border-color: var(--primary-light);
    }
    .pagination button:disabled {
      opacity: 0.4; cursor: default;
    }
    .pagination button.active {
      background: var(--primary); color: #fff;
      border-color: var(--primary);
    }
    .pagination .page-info {
      font-size: 12px; color: var(--text-sub);
      margin: 0 8px;
    }

    /* ローディング */
    .loading {
      text-align: center; padding: 60px 20px;
      color: var(--text-sub); font-size: 14px;
    }
    .loading .spinner {
      display: inline-block; width: 28px; height: 28px;
      border: 3px solid var(--border);
      border-top-color: var(--primary);
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
      margin-bottom: 12px;
    }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* 空状態 */
    .empty {
      text-align: center; padding: 60px 20px;
      color: var(--text-sub); font-size: 14px;
    }

    /* フッター */
    .footer {
      text-align: center; padding: 20px;
      font-size: 11px; color: var(--text-sub);
    }

    /* レスポンシブ */
    @media (max-width: 768px) {
      .header { padding: 20px 16px 16px; }
      .header-inner { flex-direction: column; align-items: flex-start; gap: 12px; }
      .header h1 { font-size: 18px; }

      .summary { margin: 12px auto 0; padding: 0 10px; gap: 8px; }
      .summary-chip { padding: 6px 12px; font-size: 12px; }
      .summary-chip .num { font-size: 14px; }

      .container { margin: 12px auto 20px; padding: 0 10px; }

      .toolbar {
        padding: 10px 12px;
        flex-direction: column; align-items: stretch; gap: 8px;
      }
      .toolbar input[type="text"] { width: 100%; font-size: 14px; }
      .sort-tabs { align-self: flex-start; }

      /* モバイルではカード型レイアウトに切り替え */
      table { display: block; }
      thead { display: none; }
      tbody { display: block; }
      tbody tr {
        display: flex;
        flex-wrap: wrap;
        align-items: baseline;
        gap: 0;
        padding: 10px 12px;
        border-bottom: 1px solid var(--border);
      }
      tbody tr:hover { background: var(--hover); }

      /* 上段: コード・会社名・時価総額・時刻を1行に */
      .code-cell {
        font-size: 12px; margin-right: 6px;
      }
      .company-cell {
        font-size: 12px; font-weight: 500; margin-right: auto;
      }
      .mcap-cell {
        text-align: right; font-size: 11px;
        color: var(--text-sub); margin-right: 6px;
      }
      .time-cell {
        font-size: 11px;
      }
      /* 下段: 開示内容を全幅 */
      .title-cell {
        flex-basis: 100%;
        padding-top: 4px;
        font-size: 13px; line-height: 1.5;
      }
      tbody td { padding: 0; border: none; }

      /* ページネーション */
      .pagination {
        padding: 10px 8px;
        gap: 2px; flex-wrap: wrap; justify-content: center;
      }
      .pagination button { padding: 6px 10px; font-size: 12px; }
      .pagination .page-info { font-size: 11px; width: 100%; text-align: center; margin: 4px 0 0; }

      .footer { padding: 16px 10px; }
    }
  </style>
</head>
<body>

<div class="header">
  <div class="header-inner">
    <div>
      <h1>📋 適時開示モニター</h1>
      <div class="header-sub">TDnet 適時開示情報｜REIT/ETF除外</div>
    </div>
    <div class="date-selector">
      <label for="dateSelect">開示日:</label>
      <select id="dateSelect" onchange="loadDate(this.value)">
        <option value="">読み込み中...</option>
      </select>
    </div>
  </div>
</div>

<div class="summary" id="summaryArea"></div>

<div class="container">
  <div class="card">
    <div class="toolbar">
      <input type="text" id="filterInput" placeholder="銘柄コード・会社名で絞り込み..."
             oninput="filterTable()">
      <div class="sort-tabs">
        <button class="sort-tab active" id="tabMcap" onclick="setSortMode('mcap')">時価総額順</button>
        <button class="sort-tab" id="tabTime" onclick="setSortMode('time')">時系列順</button>
      </div>
    </div>
    <div id="tableArea">
      <div class="loading">
        <div class="spinner"></div><br>
        データを読み込んでいます...
      </div>
    </div>
  </div>
</div>

<div class="footer">
  TDnet 適時開示モニター｜GitHub Actions 自動生成｜直近__RETAIN_DAYS__日分を保持
</div>

<script>
let currentData = null;
let currentPage = 1;
const PAGE_SIZE = 100;
// TDnet 原本(ブラウザ内表示できる)PDF の URL ベース。退避後の Release URL からでも
// ファイル名の TDnet ID を使って原本 URL を再構成できる。
const TDNET_PDF_BASE = 'https://www.release.tdnet.info/inbs/';
let filteredItems = [];
let visitedUrls = {};
let sortMode = 'mcap'; // 'mcap' or 'time'
let loadSeq = 0; // 日付の読み込み要求の通し番号（古い応答で新しい表示を上書きしない）

// 既読状態の保存・復元
function loadVisited() {
  try {
    const stored = localStorage.getItem('tdnet_visited');
    if (stored) visitedUrls = JSON.parse(stored);
  } catch(e) {}
}
function saveVisited() {
  try {
    localStorage.setItem('tdnet_visited', JSON.stringify(visitedUrls));
  } catch(e) {}
}
function markVisited(url) {
  visitedUrls[url] = true;
  saveVisited();
  document.querySelectorAll('.disclosure-link').forEach(a => {
    if (a.dataset.url === url) a.classList.add('visited');
  });
}

loadVisited();

async function init() {
  try {
    const resp = await fetch('data/manifest.json?' + Date.now());
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const manifest = await resp.json();
    const select = document.getElementById('dateSelect');
    select.innerHTML = '';

    if (manifest.dates.length === 0) {
      select.innerHTML = '<option value="">データなし</option>';
      document.getElementById('tableArea').innerHTML =
        '<div class="empty">まだデータがありません。初回実行後に表示されます。</div>';
      return;
    }

    manifest.dates.forEach((d, i) => {
      const opt = document.createElement('option');
      opt.value = d;
      const dt = new Date(d + 'T00:00:00');
      const weekday = ['日','月','火','水','木','金','土'][dt.getDay()];
      opt.textContent = d + ' (' + weekday + ')';
      if (i === 0) opt.selected = true;
      select.appendChild(opt);
    });

    loadDate(manifest.dates[0]);
  } catch (e) {
    document.getElementById('tableArea').innerHTML =
      '<div class="empty">データの読み込みに失敗しました。</div>';
  }
}

async function loadDate(dateStr) {
  if (!dateStr) return;
  const seq = ++loadSeq;
  const tableArea = document.getElementById('tableArea');
  tableArea.innerHTML = '<div class="loading"><div class="spinner"></div><br>データを読み込んでいます...</div>';

  try {
    const resp = await fetch('data/' + dateStr + '.json?' + Date.now());
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const data = await resp.json();
    if (seq !== loadSeq) return; // 読み込み中に別の日付が選ばれた
    currentData = data;
    // 絞り込みは日付ごとにリセットする。入力欄を先に空にしないと、表だけ前の条件で絞られたままになる。
    document.getElementById('filterInput').value = '';
    applyFilterAndSort();
  } catch (e) {
    if (seq !== loadSeq) return;
    currentData = null;
    tableArea.innerHTML = '<div class="empty">この日付のデータを読み込めませんでした。</div>';
    document.getElementById('summaryArea').innerHTML = '';
  }
}

function setSortMode(mode) {
  sortMode = mode;
  document.getElementById('tabMcap').classList.toggle('active', mode === 'mcap');
  document.getElementById('tabTime').classList.toggle('active', mode === 'time');
  applyFilterAndSort();
}

function applyFilterAndSort() {
  if (!currentData || !currentData.items) return;

  const q = document.getElementById('filterInput').value.toLowerCase();

  // フィルタ
  if (q === '') {
    filteredItems = currentData.items.slice();
  } else {
    filteredItems = currentData.items.filter(item =>
      item.code.toLowerCase().includes(q) ||
      item.company_name.toLowerCase().includes(q) ||
      item.title.toLowerCase().includes(q)
    );
  }

  // ソート
  if (sortMode === 'time') {
    filteredItems.sort((a, b) => {
      if (a.time > b.time) return -1;
      if (a.time < b.time) return 1;
      return 0;
    });
  } else {
    filteredItems.sort((a, b) => {
      const am = a.market_cap || 0, bm = b.market_cap || 0;
      if (bm !== am) return bm - am;
      if (a.code < b.code) return -1;
      if (a.code > b.code) return 1;
      if (a.time < b.time) return -1;
      if (a.time > b.time) return 1;
      return 0;
    });
  }

  currentPage = 1;
  renderAll();
}

function renderAll() {
  renderSummary();
  renderPaginationAndTable();
}

function renderSummary() {
  const total = filteredItems.length;
  const companies = new Set(filteredItems.map(i => i.code)).size;
  document.getElementById('summaryArea').innerHTML =
    '<div class="summary-chip"><span class="num">' + companies + '</span>社</div>' +
    '<div class="summary-chip"><span class="num">' + total + '</span>件の開示</div>';
}

function formatMcap(v) {
  if (!v || v <= 0) return '—';
  if (v >= 10000) return (v / 10000).toFixed(1) + '兆円';
  if (v >= 1) return v.toLocaleString('ja-JP', {maximumFractionDigits:0}) + '億円';
  return v.toFixed(1) + '億円';
}

// PDF URL（TDnet 原本でも Release アセットでも）からファイル名の TDnet ID を取り出す。
function pdfIdFromUrl(url) {
  if (!url) return '';
  let name = url.split('?')[0].split('/').pop();
  if (name.toLowerCase().endsWith('.pdf')) name = name.slice(0, -4);
  return name;
}

// 表示用のリンク先を決める。
// TDnet 原本がまだ閲覧可能な日 → 原本（新しいタブでブラウザ内表示）を最優先。
// TDnet が取り下げた後（tdnet_available === false）→ 恒久アーカイブ（DL になるが必ず開ける）。
function disclosureHref(item) {
  const url = item.pdf_url || '';
  if (!url) return '';
  const tdnetOk = !currentData || currentData.tdnet_available !== false;
  if (tdnetOk) {
    const id = pdfIdFromUrl(url);
    if (id) return TDNET_PDF_BASE + id + '.pdf';
  }
  return url;
}

function renderPaginationAndTable() {
  const total = filteredItems.length;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  if (currentPage > totalPages) currentPage = totalPages;

  const start = (currentPage - 1) * PAGE_SIZE;
  const end = Math.min(start + PAGE_SIZE, total);
  const pageItems = filteredItems.slice(start, end);

  // ページネーション HTML を生成する関数
  function buildPagHtml(goFn) {
    let h = '';
    if (totalPages > 1) {
      h = '<div class="pagination">';
      h += '<button onclick="' + goFn + '(1)" ' + (currentPage===1?'disabled':'') + '>«</button>';
      h += '<button onclick="' + goFn + '(' + (currentPage-1) + ')" ' + (currentPage===1?'disabled':'') + '>‹</button>';

      let pageStart = Math.max(1, currentPage - 3);
      let pageEnd = Math.min(totalPages, pageStart + 6);
      if (pageEnd - pageStart < 6) pageStart = Math.max(1, pageEnd - 6);

      for (let p = pageStart; p <= pageEnd; p++) {
        h += '<button onclick="' + goFn + '(' + p + ')" class="' + (p===currentPage?'active':'') + '">' + p + '</button>';
      }

      h += '<button onclick="' + goFn + '(' + (currentPage+1) + ')" ' + (currentPage===totalPages?'disabled':'') + '>›</button>';
      h += '<button onclick="' + goFn + '(' + totalPages + ')" ' + (currentPage===totalPages?'disabled':'') + '>»</button>';
      h += '<span class="page-info">' + (start+1) + '–' + end + ' / ' + total + '件</span>';
      h += '</div>';
    }
    return h;
  }

  let pagHtmlTop = buildPagHtml('goPage');
  let pagHtmlBottom = buildPagHtml('goPageAndScroll');

  // テーブル HTML
  let tblHtml = '<table id="disclosureTable"><thead><tr>' +
    '<th>コード</th><th>会社名</th><th class="right">時価総額</th><th>時刻</th><th>開示内容</th>' +
    '</tr></thead><tbody>';

  pageItems.forEach((item, idx) => {
    const mcap = formatMcap(item.market_cap);
    const isVisited = visitedUrls[item.pdf_url] ? ' visited' : '';
    let titleHtml;
    if (item.pdf_url) {
      const href = escapeHtml(disclosureHref(item));
      const key = escapeHtml(item.pdf_url); // 既読キーは安定な pdf_url のまま
      titleHtml = '<a href="' + href + '" target="_blank" rel="noopener" class="disclosure-link' + isVisited + '" data-url="' + key + '" onclick="markVisited(this.dataset.url)">' + escapeHtml(item.title) + '</a>';
    } else if (item.pdf_expired) {
      titleHtml = escapeHtml(item.title) +
        '<span class="pdf-expired" title="TDnetでのPDF公開期間（約1か月）が終了したため閲覧できません">(公開終了)</span>';
    } else {
      titleHtml = escapeHtml(item.title);
    }
    tblHtml += '<tr>' +
      '<td class="code-cell">' + escapeHtml(item.code) + '</td>' +
      '<td class="company-cell">' + escapeHtml(item.company_name) + '</td>' +
      '<td class="mcap-cell">' + mcap + '</td>' +
      '<td class="time-cell">' + escapeHtml(item.time) + '</td>' +
      '<td class="title-cell">' + titleHtml + '</td>' +
      '</tr>';
  });

  tblHtml += '</tbody></table>';

  document.getElementById('tableArea').innerHTML = pagHtmlTop + tblHtml + pagHtmlBottom;
}

function goPage(p) {
  const totalPages = Math.max(1, Math.ceil(filteredItems.length / PAGE_SIZE));
  currentPage = Math.max(1, Math.min(p, totalPages));
  renderPaginationAndTable();
}

function goPageAndScroll(p) {
  goPage(p);
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function filterTable() {
  applyFilterAndSort();
}

function escapeHtml(str) {
  const d = document.createElement('div');
  d.textContent = str;
  return d.innerHTML;
}

init();
</script>
</body>
</html>"""
