# TDnet 適時開示モニター

TDnet（適時開示情報閲覧サービス）から適時開示資料を毎営業日に自動取得し、時価総額順に整形してGmailで通知するシステムです。全件一覧はGitHub Pagesで閲覧できます。

---

## システム構成

```
GitHub Actions (毎営業日 3回)
  ├─ 17:05 JST [evening] ─┬─ 休場日判定 → 休場なら終了                 ※ cron-job.org から起動
  │                        ├─ TDnet スクレイピング (00:00〜17:00)
  │                        ├─ JPX 上場銘柄リストで REIT/ETF 除外・J-Quants で東証本則のみに絞る
  │                        ├─ 未記録の開示だけ J-Quants V2 API で時価総額取得（valuation の MktCap、自己株式控除後）
  │                        ├─ JSON 追記 → PDF を GitHub Releases へ退避 → GitHub Pages 更新
  │                        └─ Gmail 通知 (上位30件)
  │
  ├─ 00:10 JST [night] ───┬─ TDnet スクレイピング (当日全件)             ※ GitHub schedule
  │                        ├─ 未記録の開示だけ追記（書類 ID で重複排除。夕方が抜けた日は日中分も補完）
  │                        ├─ JSON 更新 → PDF 退避 → GitHub Pages 更新
  │                        └─ Gmail 通知 (差分全件。補完時は上位30件・件名に「夕方分を補完」)
  │
  └─ 05:30 JST [night 予備] ─ 同上。1回目が記録・通知済みなら何もしない（メールは増えない）
```

---

## セットアップ手順

### Step 1：リポジトリの作成

1. [GitHub](https://github.com) にログイン
2. 右上の「+」→「New repository」をクリック
3. 以下を入力：
   - **Repository name**: `tdnet-monitor`
   - **Public** を選択（GitHub Pages に必要）
   - **Add a README file** のチェックは **外す**
4. 「Create repository」をクリック

### Step 2：ローカルにプロジェクトを配置

PowerShell を開き、以下を順に実行します。

```powershell
cd ~\Documents
cd tdnet-monitor

git init
git remote add origin https://github.com/あなたのユーザー名/tdnet-monitor.git
git add .
git commit -m "Initial commit"
git branch -M main
git push -u origin main
```

### Step 3：GitHub Pages の有効化

1. GitHub リポジトリの「Settings」タブ → 左メニュー「Pages」
2. **Source**: 「Deploy from a branch」
3. **Branch**: 「main」、フォルダを「/docs」
4. 「Save」をクリック

### Step 4：Gmail アプリパスワードの取得

1. https://myaccount.google.com/security にアクセス
2. 「2段階認証プロセス」が **有効** であることを確認
3. https://myaccount.google.com/apppasswords にアクセス
4. アプリ名に「TDnet Monitor」と入力 →「作成」
5. 表示される **16桁のパスワード** をコピー

### Step 5：GitHub Secrets の設定

リポジトリの「Settings」→「Secrets and variables」→「Actions」で以下を登録：

| Name | Value |
|------|-------|
| `GMAIL_ADDRESS` | 送信元Gmailアドレス |
| `GMAIL_APP_PASSWORD` | Step 4 の16桁パスワード |
| `NOTIFY_TO` | 通知先メールアドレス |
| `JQUANTS_API_KEY` | J-Quants Light 以上のプランの API キー |

### Step 6：動作テスト

1. GitHub リポジトリの「Actions」タブ
2. 「TDnet Daily Monitor」→「Run workflow」
3. `evening` または `night` を選択 →「Run workflow」
4. 実行ログでエラーがないことを確認
5. Gmailに通知が届くことを確認

---

## ファイル構成

```
tdnet-monitor/
├── .github/workflows/
│   ├── daily_monitor.yml    # GitHub Actions 定義（3回/日）
│   ├── tests.yml            # push 時の pytest・ベンダリング検査
│   └── mirror_backfill.yml  # 既存PDFをReleasesへ退避する手動ジョブ（一回限り）
├── scripts/
│   ├── main.py              # メイン処理
│   ├── daily_store.py       # 日次 JSON の列挙・アトミック書き込み・保持日数（共通処理）
│   ├── tdnet_scraper.py     # TDnet スクレイピング
│   ├── filter_reit_etf.py   # REIT/ETF 除外
│   ├── market_cap_jquants.py # 時価総額取得（J-Quants V2、主データソース）※正本は market-scripts-common（ベンダリング・直接編集禁止）
│   ├── market_cap_yahoo.py  # 時価総額取得（Yahoo Finance JP、新規上場銘柄フォールバック）※同上
│   ├── check_vendor.py      # ベンダリングのドリフト検知（vendor.lock.json と突合・CIで実行）
│   ├── html_generator.py    # HTML 生成
│   ├── pdf_archive.py       # 適時開示PDFを GitHub Releases へ退避・リンク書換え
│   ├── mirror_backfill.py   # 既存JSONのPDFを一括退避（一回限り）
│   └── gmail_sender.py      # Gmail 送信
├── docs/
│   ├── index.html           # GitHub Pages（自動更新）
│   └── data/                # 日次 JSON データ（直近90日ローリング保持）
├── cache/
│   └── jpx_excluded.json    # JPX 上場銘柄一覧から得た REIT/ETF 除外コード（取得失敗時のフォールバック。変化時のみ更新）
├── requirements.txt
└── README.md
```

---

## 実行スケジュール

| 時刻 (JST) | モード | 起動 | 取得範囲 | メール |
|------------|--------|------|---------|--------|
| 17:05 | evening | cron-job.org → workflow_dispatch | 00:00〜17:00 | 上位30件 |
| 00:10 | night | GitHub schedule（数時間遅れることがある） | 当日全件（未記録分だけ追記） | 未通知分の全件。夕方が抜けた日は上位30件＋件名「夕方分を補完」 |
| 05:30 | night 予備 | GitHub schedule | 同上 | 1回目が送れなかった時だけ。それ以外は記録のみ |

- 土日祝日・東証休場日はスキップされます
- 実行履歴は GitHub の Actions タブで確認できます
- 記録の単位は TDnet の書類 ID なので、どの実行も重複なく再実行できます。`Run workflow` の `send_email=false` で記録のみのリプレイが可能（対象日は `target_date`。空欄の場合、手動の night は JST 17時前の実行なら前日・17時以降なら当日が対象）
- schedule 起動の night（00:10 / 05:30）は、何時間遅れて動いても「実行した日の前日」が対象（GitHub の遅延で 17 時を過ぎて動いた回が当日分の night として扱われ、その日の夜間開示が通知・記録から漏れるのを防ぐ）
- メールの制御: 日次 JSON の `notified`（モード別の通知済みフラグ）と各項目の `pending_notify`（記録済み・未通知）。「未通知の項目がある」かつ「そのモードで未通知」の時だけ送るため、予備実行・手動再実行・遅れて見つかった追加分でメールは増えない

---

## トラブルシューティング

| 症状 | 対処 |
|------|------|
| Actions が動かない | Settings → Actions → General →「Allow all actions」を確認 |
| メールが届かない | Secrets の値を再確認。アプリパスワードにスペースが入っていないか確認 |
| 夕方のメールが来なかった | cron-job.org 側で起動しなかった可能性。深夜の実行が日中分を補完し、件名「夕方分を補完」で届く（上位30件）。Actions タブで evening の実行有無を確認 |
| 深夜のメールが来なかった | 1回目（00:10）が失敗しても予備（05:30）が送る。両方来ない場合は Actions の失敗ログを確認。JSON の `notified.night` が無いまま `pending_notify` が残っていれば `Run workflow`（night）で再送できる |
| 件名に「⚠テスト失敗」が付いた | 実行前の pytest（`Pre-run tests` ステップ）が失敗した。配信はいつも通り行われている。Actions のログで失敗したテストを確認し、依存ライブラリの新バージョンが原因なら `requirements.txt` で上限を指定する |
| Pages が表示されない | Settings → Pages で Branch: main / Folder: /docs を確認 |
| 時価総額が「—」 | `JQUANTS_API_KEY` 未設定、または Light 未満のプラン (Free は12週間遅延で当日値なし)。新規上場銘柄は Yahoo Finance JP 側も失敗した場合に発生 |
| PDFリンクが404 | 配信元(TDnet)は約1か月でPDFを削除する。当日分は自動で GitHub Releases へ退避するため**90日間は**開ける。退避前に配信元から消えた分は一覧上で「(公開終了)」と表示。90日を超えた分は JSON ごと削除され一覧からも消える（復元不可） |

---

## 技術仕様

- **REIT/ETF 除外**: JPX 上場銘柄一覧（`data_j.xlsx`）の「市場・商品区分」列から正確に判定（証券コード範囲は不使用）。JPX から取得できない場合は前回取得分 `cache/jpx_excluded.json` を使う（2026-09-03 に JPX が .xls → .xlsx へ切り替え、旧 URL が 404 になり除外が無効化された教訓）
- **時価総額**: J-Quants V2 API `equities/valuation` の `MktCap`（百万円→億円換算。当日終値 × **自己株式を控除した株式数**、分割・併合対応済。発行済株式数ベースより自己株式分だけ小さい）。Light プラン以上が必要。MktCap が無い新規上場銘柄（最初の決算短信前）は Yahoo Finance JP からフォールバック取得。共有スクリプト v2.0.0 導入（2026-09-24）より前に保存された日次 JSON は旧方式（`ShOutFY` × `AdjC`・分割補正、自己株式込み）の値のまま
- **休場日判定**: `jpholiday`（祝日）+ 土日 + 年末年始（12/31〜1/3）
- **データ保持**: 開示日から **90日間のローリング保持**。91日以上経過した分は日次 JSON も Release 上の PDF も自動削除する（配信元 TDnet も約30日で消すため復元不可）。削除は毎営業日の実行で `cleanup_old_data`（JSON）と `pdf_archive.cleanup_expired_assets`（Release アセット）が同一 cutoff で実施。基準は実行日（JST）
- **PDF退避**: 配信元(TDnet `release.tdnet.info`)は PDF を約1か月しか保持しないため、毎回の実行で PDF を **GitHub Releases**（**1営業日=1リリース**、タグ `pdf-YYYYMMDD`、アセット名 `{TDnet ID}.pdf`）へ退避し、JSON のリンクを恒久URL（`https://github.com/<owner>/<repo>/releases/download/pdf-YYYYMMDD/<ID>.pdf`）へ書き換える。GitHub の上限は1リリース1000アセットのため、決算ピーク日（1日1000件超）は超過分を追加パート `pdf-YYYYMMDD-2`, `-3` … へ自動振り分け（1リリース900件未満）。退避は `gh` CLI で行い、Actions では `GH_TOKEN`(=`github.token`)、ローカルでは `gh auth login` 済みであることが必要。冪等（退避済みは再取得しない）。GitHub 側の一時障害（5xx・レート制限）は待って再試行し、再試行を使い切ったらその回の退避は打ち切って通知へ進む。残った分は以後の実行が直近10日分の JSON を見直して再退避する。第三者アーカイブには依存しない

### 既存分の一括退避（一回限り）

過去に保存済みで「まだ配信元に残っている」PDF を退避するには、Actions タブ →「Mirror TDnet PDFs (backfill)」→ Run workflow を実行する（または `gh auth login` 済みのローカルで `cd scripts && python mirror_backfill.py`）。配信元は約1か月で消すため**早く実行するほど取りこぼしが少ない**。途中で失敗しても再実行で続きから処理する。
