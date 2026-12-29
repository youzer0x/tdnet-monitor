"""market_cap_jquants の単体テスト（ネット非接触）。

market-scripts-common の同名テストのコピー（sync 対象外・手動同期）。HTTP は `_request` を monkeypatch して差し替え、
Yahoo フォールバックは market_cap_yahoo.fetch_market_cap_yahoo を差し替える。
"""
from datetime import date

import pytest

import market_cap_jquants as mc
import market_cap_yahoo


@pytest.fixture(autouse=True)
def _clear_caches():
    mc._PRICES_CACHE.clear()
    mc._VALUATION_CACHE.clear()
    yield
    mc._PRICES_CACHE.clear()
    mc._VALUATION_CACHE.clear()


def _fake_request(pages: dict[tuple[str, str], list[dict]], calls: list | None = None):
    """(path, date) → rows の辞書から _request の代替を作る。未登録は空リスト。"""
    def fake(api_key, path, params):
        if calls is not None:
            calls.append((path, params.get("date")))
        return pages.get((path, params.get("date")), [])
    return fake


def test_normalize_5digit_numeric():
    assert mc._normalize_code("72030") == "7203"   # 末尾0を落として4桁
    assert mc._normalize_code("97600") == "9760"


def test_normalize_already_4digit():
    assert mc._normalize_code("7203") == "7203"     # 5桁でなければそのまま


def test_normalize_alphanumeric_code_strips_reserved_zero():
    # 新方式の英数字コード（例 285A）も J-Quants では末尾に予約桁 0 が付く（285A0）。
    # TDnet 側は "285A" 表記なので末尾 0 を外す（jquants.code4 と同一）。以前は "285A0" の
    # まま返しており、fetch_tse_codes の突合で英字コード銘柄が全件除外されていた（仕様変更）。
    assert mc._normalize_code("285A0") == "285A"
    assert mc._normalize_code("133A0") == "133A"


def test_normalize_5digit_not_ending_in_zero_kept():
    assert mc._normalize_code("25935") == "25935"   # 優先株等の 5 桁コードは不変


def test_fetch_tse_codes_normalizes_alphanumeric(monkeypatch):
    # 公開関数の挙動を固定: bars/daily の 5 桁コードを TDnet 表記に正規化した集合を返す。
    monkeypatch.setenv("JQUANTS_API_KEY", "x")
    monkeypatch.setattr(mc, "_fetch_close_prices",
                        lambda key, d: ({"72030": 1.0, "285A0": 2.0, "25935": 3.0}, d))
    assert mc.fetch_tse_codes(date(2026, 9, 17)) == {"7203", "285A", "25935"}


def test_fetch_tse_codes_without_api_key_is_empty(monkeypatch):
    monkeypatch.delenv("JQUANTS_API_KEY", raising=False)
    assert mc.fetch_tse_codes(date(2026, 9, 17)) == set()


# --- valuation API の MktCap（v2.0.0〜） ---

def test_mktcap_oku_converts_million_yen_to_oku():
    assert mc._mktcap_oku(1077137.0) == 10771.37  # Preserve precision for screening.
    assert mc._mktcap_oku(5) == 0.05
    assert mc._mktcap_oku(None) is None


def test_fetch_valuation_looks_back_and_skips_null(monkeypatch, capsys):
    d = date(2026, 9, 24)
    pages = {
        # 当日分はまだ無い（空）→ 前日を採用
        ("/equities/valuation", "2026-09-23"): [
            {"Code": "72030", "MktCap": 4500000.0},
            {"Code": "13050", "MktCap": None},    # ETF 等は null → 除外
        ],
    }
    monkeypatch.setattr(mc, "_request", _fake_request(pages))
    mcaps, used = mc._fetch_valuation_mktcaps("k", d)
    assert used == date(2026, 9, 23)
    assert mcaps == {"72030": 45000.0}
    # 前日終値ベースの値を採用したことはログで警告する
    assert "WARN" in capsys.readouterr().out


def test_fetch_valuation_same_day_has_no_warning(monkeypatch, capsys):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 100.0}])
    mc._fetch_valuation_mktcaps("k", d)
    assert "WARN" not in capsys.readouterr().out


def test_fetch_valuation_uses_cache_on_second_call(monkeypatch):
    d = date(2026, 9, 24)
    calls: list = []
    pages = {("/equities/valuation", "2026-09-24"): [{"Code": "72030", "MktCap": 100.0}]}
    monkeypatch.setattr(mc, "_request", _fake_request(pages, calls))
    first = mc._fetch_valuation_mktcaps("k", d)
    second = mc._fetch_valuation_mktcaps("k", d)
    assert first == second == ({"72030": 1.0}, d)
    assert calls == [("/equities/valuation", "2026-09-24")]


def test_fetch_valuation_all_empty_returns_empty_and_caches(monkeypatch):
    d = date(2026, 9, 24)
    calls: list = []
    monkeypatch.setattr(mc, "_request", _fake_request({}, calls))
    assert mc._fetch_valuation_mktcaps("k", d) == ({}, d)
    n = len(calls)
    assert n == mc.LOOKBACK_DAYS + 1
    assert mc._fetch_valuation_mktcaps("k", d) == ({}, d)
    assert len(calls) == n   # 空もキャッシュし再取得しない


def _setup_valuation(monkeypatch, d: date, rows: list[dict]):
    pages = {("/equities/valuation", d.isoformat()): rows}
    monkeypatch.setattr(mc, "_request", _fake_request(pages))


def _forbid_yahoo(monkeypatch):
    def boom(code):
        raise AssertionError(f"Yahoo must not be called for {code}")
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo", boom)


def test_compute_one_uses_valuation_mktcap(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 4500000.0}])
    _forbid_yahoo(monkeypatch)
    prices = {"72030": 2800.0}
    # 株数・期末日は返さない（None）、corr は 1.0 固定（戻り値互換）
    assert mc.compute_one("k", "7203", prices, d) == (45000.0, None, None, 1.0, "jquants")


def test_compute_one_alphanumeric_code(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "285A0", "MktCap": 12340.0}])
    _forbid_yahoo(monkeypatch)
    assert mc.compute_one("k", "285A", {"285A0": 1000.0}, d) == (123.4, None, None, 1.0, "jquants")


def test_compute_one_non_tse_is_skipped(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "99990", "MktCap": 100.0}])
    _forbid_yahoo(monkeypatch)
    assert mc.compute_one("k", "9999", {"72030": 1.0}, d) == (None, None, None, 1.0, "skipped_non_tse")


def test_compute_one_null_mktcap_falls_back_to_yahoo(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 100.0},
                                      {"Code": "999A0", "MktCap": None}])
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo",
                        lambda code: 321.0 if code == "999A" else None)
    assert mc.compute_one("k", "999A", {"999A0": 500.0}, d) == (321.0, None, None, 1.0, "yahoo")


def test_compute_one_yahoo_failure_returns_none(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 100.0}])
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo", lambda code: None)
    assert mc.compute_one("k", "1234", {"12340": 500.0}, d) == (None, None, None, 1.0, None)


def test_compute_one_zero_mktcap_is_kept(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 0.0}])
    _forbid_yahoo(monkeypatch)
    assert mc.compute_one("k", "7203", {"72030": 1.0}, d) == (0.0, None, None, 1.0, "jquants")


def test_compute_one_valuation_error_does_not_hit_yahoo_nor_retry(monkeypatch):
    d = date(2026, 9, 24)
    calls: list = []

    def fail(api_key, path, params):
        calls.append(path)
        raise RuntimeError("valuation down")
    monkeypatch.setattr(mc, "_request", fail)
    _forbid_yahoo(monkeypatch)
    prices = {"72030": 1.0, "67580": 1.0}
    assert mc.compute_one("k", "7203", prices, d) == (None, None, None, 1.0, None)
    assert mc.compute_one("k", "6758", prices, d) == (None, None, None, 1.0, None)
    assert calls == ["/equities/valuation"]   # 失敗をキャッシュし銘柄ごとに再試行しない


def test_compute_one_empty_valuation_does_not_hit_yahoo(monkeypatch):
    d = date(2026, 9, 24)
    monkeypatch.setattr(mc, "_request", _fake_request({}))
    _forbid_yahoo(monkeypatch)
    assert mc.compute_one("k", "7203", {"72030": 1.0}, d) == (None, None, None, 1.0, None)


def test_fetch_market_caps_mixed(monkeypatch):
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")
    pages = {
        ("/equities/bars/daily", "2026-09-24"): [
            {"Code": "72030", "AdjC": 2800.0},
            {"Code": "285A0", "AdjC": 1000.0},
            {"Code": "999A0", "AdjC": 500.0},
        ],
        ("/equities/valuation", "2026-09-24"): [
            {"Code": "72030", "MktCap": 4500000.0},
            {"Code": "285A0", "MktCap": 12340.0},
            {"Code": "999A0", "MktCap": None},
        ],
    }
    monkeypatch.setattr(mc, "_request", _fake_request(pages))
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo",
                        lambda code: 321.0 if code == "999A" else None)
    got = mc.fetch_market_caps({"7203", "285A", "999A", "9999"}, d)
    # 9999 は bars/daily に無い（非東証）→ 結果に含まれない
    assert got == {"7203": 45000.0, "285A": 123.4, "999A": 321.0}


def test_fetch_market_caps_valuation_error_returns_empty(monkeypatch):
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")

    def fake(api_key, path, params):
        if path == "/equities/valuation":
            raise RuntimeError("valuation down")
        return [{"Code": "72030", "AdjC": 2800.0}]
    monkeypatch.setattr(mc, "_request", fake)
    _forbid_yahoo(monkeypatch)
    assert mc.fetch_market_caps({"7203"}, d) == {}


def test_fetch_market_caps_empty_valuation_returns_empty(monkeypatch):
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")
    pages = {("/equities/bars/daily", "2026-09-24"): [{"Code": "72030", "AdjC": 2800.0}]}
    monkeypatch.setattr(mc, "_request", _fake_request(pages))
    _forbid_yahoo(monkeypatch)
    assert mc.fetch_market_caps({"7203"}, d) == {}


def test_fetch_market_caps_without_api_key_is_empty(monkeypatch):
    monkeypatch.delenv("JQUANTS_API_KEY", raising=False)
    assert mc.fetch_market_caps({"7203"}, date(2026, 9, 24)) == {}


# --- 異常行の隔離・早期打ち切り・Yahoo へ渡すコード ---

def test_fetch_valuation_isolates_invalid_rows(monkeypatch, capsys):
    # 1行の異常値（負・非数値）で全銘柄の時価総額を失わない。その銘柄だけ None（取得失敗）で記録する。
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [
        {"Code": "72030", "MktCap": 4500000.0},
        {"Code": "11110", "MktCap": -1},
        {"Code": "22220", "MktCap": "n/a"},
        {"Code": "33330", "MktCap": 10 ** 400},  # float に収まらない巨大整数（OverflowError）
        {"MktCap": 100.0},                      # Code 欠落: どの銘柄か特定できないので使わない
        {"Code": ["x"], "MktCap": 100.0},       # Code が文字列でない行も同じ扱い
        {"Code": "13050", "MktCap": None},      # null は従来どおり静かに除外（警告対象外）
    ])
    mcaps, used = mc._fetch_valuation_mktcaps("k", d)
    assert (mcaps, used) == (
        {"72030": 45000.0, "11110": None, "22220": None, "33330": None}, d)
    out = capsys.readouterr().out
    assert "3 code(s) with invalid MktCap" in out
    assert "ignored 2 row(s) without a usable Code" in out


def test_fetch_valuation_duplicate_code_last_row_wins_and_warning_counts_codes(monkeypatch, capsys):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": -1},
                                      {"Code": "72030", "MktCap": 4500000.0}])
    assert mc._fetch_valuation_mktcaps("k", d) == ({"72030": 45000.0}, d)
    assert "invalid MktCap" not in capsys.readouterr().out   # 最終的に異常な銘柄は無い


def test_compute_one_invalid_row_affects_only_that_code(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 4500000.0},
                                      {"Code": "11110", "MktCap": float("nan")}])
    _forbid_yahoo(monkeypatch)
    prices = {"72030": 2800.0, "11110": 100.0}
    assert mc.compute_one("k", "7203", prices, d) == (45000.0, None, None, 1.0, "jquants")
    # 異常行の銘柄は取得失敗。API の異常であって「値が無い」ではないので Yahoo へは流さない
    assert mc.compute_one("k", "1111", prices, d) == (None, None, None, 1.0, None)
    assert mc.compute_one_detailed("k", "1111", prices, d).status == "unavailable"


def test_day_without_any_usable_mktcap_fails_closed_for_every_code(monkeypatch, capsys):
    # MktCap の入った行が全て異常値の日は応答全体が壊れているとみなす。前日へ遡らず、行の無い
    # 銘柄（9984）も含めて Yahoo へ流さず、全銘柄を取得失敗にする。
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")
    calls: list = []
    pages = {
        ("/equities/bars/daily", "2026-09-24"): [{"Code": "72030", "AdjC": 2800.0},
                                                 {"Code": "99840", "AdjC": 9000.0}],
        ("/equities/valuation", "2026-09-24"): [{"Code": "72030", "MktCap": -5},
                                                {"Code": "13050", "MktCap": None}],
        ("/equities/valuation", "2026-09-23"): [{"Code": "72030", "MktCap": 4500000.0}],
    }
    monkeypatch.setattr(mc, "_request", _fake_request(pages, calls))
    _forbid_yahoo(monkeypatch)
    assert mc.fetch_market_caps({"7203", "9984"}, d) == {}
    assert ("/equities/valuation", "2026-09-23") not in calls
    assert "Valuation fetch failed: ValueError" in capsys.readouterr().out


def test_compute_one_caches_failure_when_day_has_no_usable_mktcap(monkeypatch):
    d = date(2026, 9, 24)
    calls: list = []
    pages = {("/equities/valuation", "2026-09-24"): [{"Code": "72030", "MktCap": "broken"}]}
    monkeypatch.setattr(mc, "_request", _fake_request(pages, calls))
    _forbid_yahoo(monkeypatch)
    prices = {"72030": 2800.0, "99840": 9000.0}
    assert mc.compute_one("k", "7203", prices, d) == (None, None, None, 1.0, None)
    assert mc.compute_one("k", "9984", prices, d) == (None, None, None, 1.0, None)   # 行の無い銘柄
    assert calls == [("/equities/valuation", "2026-09-24")]   # 失敗をキャッシュし、再取得しない


def test_fetch_valuation_rejects_day_with_only_unidentifiable_rows(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"MktCap": 100.0}, {"Code": None, "MktCap": 200.0}])
    with pytest.raises(ValueError, match="no usable MktCap"):
        mc._fetch_valuation_mktcaps("k", d)


def test_compute_one_passes_4char_code_to_yahoo_even_for_5digit_input(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 100.0}])
    seen: list = []
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo",
                        lambda code: (seen.append(code), 321.0)[1])
    assert mc.compute_one("k", "999A0", {"999A0": 500.0}, d) == (321.0, None, None, 1.0, "yahoo")
    assert seen == ["999A"]   # Yahoo の銘柄 URL は 4 桁表記


def test_fetch_market_caps_without_prices_stops_before_valuation(monkeypatch, capsys):
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")
    calls: list = []
    monkeypatch.setattr(mc, "_request", _fake_request({}, calls))
    _forbid_yahoo(monkeypatch)
    assert mc.fetch_market_caps({"7203"}, d) == {}
    assert {path for path, _ in calls} == {"/equities/bars/daily"}   # valuation は叩かない
    assert "No close prices" in capsys.readouterr().out


def test_fetch_market_caps_price_error_returns_empty(monkeypatch):
    d = date(2026, 9, 24)
    monkeypatch.setenv("JQUANTS_API_KEY", "k")
    calls: list = []

    def fail(api_key, path, params):
        calls.append(path)
        raise RuntimeError("bars down")
    monkeypatch.setattr(mc, "_request", fail)
    _forbid_yahoo(monkeypatch)
    assert mc.fetch_market_caps({"7203"}, d) == {}
    assert calls == ["/equities/bars/daily"]


def test_compute_one_detailed_statuses(monkeypatch):
    d = date(2026, 9, 24)
    _setup_valuation(monkeypatch, d, [{"Code": "72030", "MktCap": 4500000.0},
                                      {"Code": "999A0", "MktCap": None}])
    monkeypatch.setattr(market_cap_yahoo, "fetch_market_cap_yahoo", lambda code: 321.0)
    prices = {"72030": 2800.0, "999A0": 500.0}
    assert mc.compute_one_detailed("k", "7203", prices, d) == mc.MarketCapResult(45000.0, "jquants", d, "current")
    assert mc.compute_one_detailed("k", "999A", prices, d) == mc.MarketCapResult(321.0, "yahoo", None, "yahoo")
    assert mc.compute_one_detailed("k", "9999", prices, d) == mc.MarketCapResult(
        None, "skipped_non_tse", None, "unavailable")


# --- _request（HTTP 層）: requests.get を差し替えて再試行方針を固定 ---

class _HttpResp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise mc.requests.HTTPError(f"{self.status_code} error", response=self)

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.fixture
def http(monkeypatch):
    """応答（_HttpResp / 例外）を順に返す requests.get を差し込む。記録: http.params / http.sleeps。"""
    class Http:
        def queue(self, *responses):
            pending = list(responses)

            def get(url, headers=None, params=None, timeout=None):
                self.params.append(dict(params))
                assert headers == {"x-api-key": "k"}
                resp = pending.pop(0)
                if isinstance(resp, Exception):
                    raise resp
                return resp
            monkeypatch.setattr(mc.requests, "get", get)

    h = Http()
    h.params, h.sleeps = [], []
    monkeypatch.setattr(mc.time, "sleep", h.sleeps.append)
    return h


def test_request_follows_pagination(http):
    http.queue(_HttpResp(body={"data": [{"Code": "1"}], "pagination_key": "p2"}),
               _HttpResp(body={"data": [{"Code": "2"}]}))
    assert mc._request("k", "/equities/valuation", {"date": "2026-09-24"}) == [{"Code": "1"}, {"Code": "2"}]
    assert http.params == [{"date": "2026-09-24"}, {"date": "2026-09-24", "pagination_key": "p2"}]


def test_request_raises_when_pagination_does_not_finish(http, monkeypatch):
    monkeypatch.setattr(mc, "_MAX_PAGES", 2)
    http.queue(_HttpResp(body={"data": [], "pagination_key": "p2"}),
               _HttpResp(body={"data": [], "pagination_key": "p3"}))
    with pytest.raises(RuntimeError, match="pagination did not finish"):
        mc._request("k", "/equities/valuation", {})


def test_request_retries_429_5xx_and_network_errors(http):
    http.queue(_HttpResp(429), _HttpResp(503), mc.requests.ConnectionError("reset"),
               _HttpResp(body={"data": [{"Code": "1"}]}))
    assert mc._request("k", "/equities/valuation", {}) == [{"Code": "1"}]
    assert len(http.params) == 4


def test_request_429_exhausted_does_not_sleep_after_last_attempt(http):
    http.queue(*[_HttpResp(429) for _ in range(mc.MAX_RETRY)])
    with pytest.raises(RuntimeError, match="exhausted retries"):
        mc._request("k", "/equities/valuation", {})
    assert len(http.params) == mc.MAX_RETRY
    assert len(http.sleeps) == mc.MAX_RETRY - 1   # 最後の試行のあとは待たない


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_request_does_not_retry_client_errors(http, status):
    # キー失効などは待っても回復しない。以前は 4 回待って再試行していた。
    http.queue(_HttpResp(status))
    with pytest.raises(mc.requests.HTTPError):
        mc._request("k", "/equities/valuation", {})
    assert len(http.params) == 1 and http.sleeps == []


def test_request_5xx_exhausted_raises_http_error(http):
    http.queue(*[_HttpResp(500) for _ in range(mc.MAX_RETRY)])
    with pytest.raises(mc.requests.HTTPError):
        mc._request("k", "/equities/valuation", {})
    assert len(http.params) == mc.MAX_RETRY


def test_request_rejects_non_object_body(http):
    http.queue(_HttpResp(body=[]))
    with pytest.raises(RuntimeError, match="not a JSON object"):
        mc._request("k", "/equities/valuation", {})
