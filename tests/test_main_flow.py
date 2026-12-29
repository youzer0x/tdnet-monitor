"""main.main() を通しで動かす結合テスト（ネット非接触）。

外部に出る部分（TDnet 取得・JPX 除外リスト・J-Quants・メール送信・TDnet 生存確認）だけを代役に
差し替え、記録 → 保守 → 通知判定 → 保存の一連を tmp_path 上で確認する。時刻は main(now_jst=...) で固定。
"""
import json
from datetime import date, datetime

import pytest

import filter_reit_etf
import gmail_sender
import main
import market_cap_jquants
import pdf_archive
import tdnet_scraper
from tdnet_scraper import Disclosure

JST = main.JST
DAY = date(2026, 12, 16)          # 水曜（開場日）
PREV = date(2026, 12, 15)


def _d(time, code, title, n):
    return Disclosure(time=time, code=code, company_name="会社" + code, title=title,
                      pdf_url=f"https://www.release.tdnet.info/inbs/1401202612160000{n:02d}.pdf")


MORNING = _d("09:00", "7203", "朝の開示", 1)
AFTERNOON = _d("16:30", "6758", "午後の開示", 2)
ETF = _d("10:00", "1326", "ETF の開示", 3)               # JPX 除外リストで落ちる
PRO_MARKET = _d("11:00", "2750", "プロマーケットの開示", 4)  # 東証本則でないので落ちる
EARLY_EVENING = _d("17:30", "9984", "17時半の開示", 5)   # evening の窓（〜17:00）の外
LATE = _d("20:00", "8306", "夜の開示", 6)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """main() の外部依存を代役にし、送信されたメールと取得要求を記録する。"""
    state = {"listing": {}, "mails": [], "fetched": []}

    def _fetch(target_date):
        state["fetched"].append(target_date)
        return list(state["listing"].get(target_date, []))

    def _send(html, target_date, subject_suffix="", subject_prefix=""):
        state["mails"].append({"date": target_date, "suffix": subject_suffix, "html": html})

    monkeypatch.setattr(tdnet_scraper, "fetch_disclosures", _fetch)
    monkeypatch.setattr(filter_reit_etf, "get_excluded_codes", lambda: {"1326"})
    monkeypatch.setattr(market_cap_jquants, "fetch_tse_codes", lambda d: {"7203", "6758", "9984", "8306", "1326"})
    monkeypatch.setattr(market_cap_jquants, "fetch_market_caps",
                        lambda codes, d: {c: {"7203": 400000.0, "6758": 200000.0}.get(c, 1000.0) for c in codes})
    monkeypatch.setattr(pdf_archive, "refresh_tdnet_availability", lambda data_dir, today=None: {})
    monkeypatch.setattr(gmail_sender, "send_gmail", _send)

    monkeypatch.setenv("DOCS_DIR", str(tmp_path))
    monkeypatch.setenv("ARCHIVE_PDFS", "0")              # gh を使う退避は対象外
    monkeypatch.setenv("SEND_EMAIL", "1")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    for name in ("TARGET_DATE", "GITHUB_ENV", "PYTEST_OUTCOME", "GITHUB_EVENT_NAME", "RUN_MODE"):
        monkeypatch.delenv(name, raising=False)

    def run(mode, now, scheduled=False):
        monkeypatch.setenv("RUN_MODE", mode)
        if scheduled:
            monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
        else:
            monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
        main.main(now_jst=now)

    def day(d=DAY):
        return json.loads((tmp_path / "data" / f"{d.isoformat()}.json").read_text(encoding="utf-8"))

    state["run"], state["day"], state["docs"] = run, day, tmp_path
    return state


def test_evening_then_night_then_backup(env):
    # ── 17:05 evening: 窓内の東証本則銘柄だけを記録し、メールを1通送る
    env["listing"][DAY] = [EARLY_EVENING, AFTERNOON, PRO_MARKET, ETF, MORNING]     # TDnet は新しい順
    env["run"]("evening", datetime(2026, 12, 16, 17, 5, tzinfo=JST))

    data = env["day"]()
    assert [it["code"] for it in data["items"]] == ["7203", "6758"]               # 時価総額降順
    assert data["company_count"] == 2 and data["total_count"] == 2
    assert data["notified"] == {"evening": True}
    assert all("pending_notify" not in it for it in data["items"])
    assert len(env["mails"]) == 1 and env["mails"][0]["suffix"] == ""
    assert "朝の開示" in env["mails"][0]["html"] and "17時半の開示" not in env["mails"][0]["html"]
    assert json.loads((env["docs"] / "data" / "manifest.json").read_text(encoding="utf-8")) == {"dates": ["2026-12-16"]}
    assert (env["docs"] / "index.html").exists()

    # ── 18:15 に遅延して動いた schedule 実行: 前日分を見るだけで、当日分には触れない
    env["run"]("night", datetime(2026, 12, 16, 18, 15, tzinfo=JST), scheduled=True)
    assert env["fetched"][-1] == PREV
    assert env["day"]()["notified"] == {"evening": True} and len(env["mails"]) == 1

    # ── 翌朝の night（schedule）: 当日全件を取り直し、未記録分だけ追記して夜間メールを送る
    env["listing"][DAY] = [LATE, EARLY_EVENING, AFTERNOON, PRO_MARKET, ETF, MORNING]
    env["run"]("night", datetime(2026, 12, 17, 7, 36, tzinfo=JST), scheduled=True)
    assert env["fetched"][-1] == DAY

    data = env["day"]()
    assert sorted(it["code"] for it in data["items"]) == ["6758", "7203", "8306", "9984"]
    assert data["notified"] == {"evening": True, "night": True}
    assert len(env["mails"]) == 2 and env["mails"][1]["suffix"] == "（夜間更新分）"
    night_html = env["mails"][1]["html"]
    assert "夜の開示" in night_html and "17時半の開示" in night_html
    assert "朝の開示" not in night_html                                            # 夕方に通知済みの分は送らない

    # ── 予備の night: 何も増えない・メールも増えない
    before = env["day"]()
    env["run"]("night", datetime(2026, 12, 17, 12, 7, tzinfo=JST), scheduled=True)
    assert env["day"]() == before and len(env["mails"]) == 2


def test_night_compensates_when_evening_did_not_run(env):
    env["listing"][DAY] = [LATE, AFTERNOON, MORNING]
    env["run"]("night", datetime(2026, 12, 17, 0, 10, tzinfo=JST), scheduled=True)

    data = env["day"]()
    assert len(data["items"]) == 3 and data["notified"] == {"evening": True, "night": True}
    assert len(env["mails"]) == 1 and "夕方分を補完" in env["mails"][0]["suffix"]


def test_send_failure_keeps_pending_so_next_run_can_resend(env, monkeypatch):
    env["listing"][DAY] = [AFTERNOON, MORNING]

    def _boom(*a, **k):
        raise OSError("smtp down")

    monkeypatch.setattr(gmail_sender, "send_gmail", _boom)
    with pytest.raises(OSError):
        env["run"]("evening", datetime(2026, 12, 16, 17, 5, tzinfo=JST))

    # 記録は残り、未通知のまま（notified も立たない）→ 次の実行が送る
    data = env["day"]()
    assert len(data["items"]) == 2 and data["notified"] == {}
    assert all(it.get("pending_notify") for it in data["items"])


def test_send_email_off_records_without_mail(env, monkeypatch):
    env["listing"][DAY] = [AFTERNOON, MORNING]
    monkeypatch.setenv("SEND_EMAIL", "0")
    env["run"]("evening", datetime(2026, 12, 16, 17, 5, tzinfo=JST))
    assert env["mails"] == [] and env["day"]()["notified"] == {"evening": True}


def test_market_closed_day_does_nothing(env):
    env["run"]("evening", datetime(2026, 12, 19, 17, 5, tzinfo=JST))               # 土曜
    assert env["fetched"] == [] and not (env["docs"] / "data").exists()


def test_fetch_failure_still_runs_maintenance_and_sends_nothing(env, monkeypatch):
    def _boom(target_date):
        raise RuntimeError("TDnet down")

    monkeypatch.setattr(tdnet_scraper, "fetch_disclosures", _boom)
    env["run"]("evening", datetime(2026, 12, 16, 17, 5, tzinfo=JST))
    assert env["mails"] == []
    assert json.loads((env["docs"] / "data" / "manifest.json").read_text(encoding="utf-8")) == {"dates": []}
