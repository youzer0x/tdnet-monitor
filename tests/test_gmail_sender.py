"""gmail_sender.py の単体テスト（件名・宛先の組み立てと、SMTP を代役に差し替えた送信手順）。"""
from datetime import date

import pytest

import gmail_sender
from gmail_sender import build_subject

D = date(2026, 9, 17)


def test_build_subject_plain():
    assert build_subject(D) == "【適時開示】2026/09/17 の開示情報"


def test_build_subject_suffix():
    assert build_subject(D, "（夜間更新分）") == "【適時開示】2026/09/17 の開示情報（夜間更新分）"


def test_build_subject_prefix_and_suffix():
    assert (build_subject(D, "（夜間更新分）", "⚠テスト失敗 ")
            == "⚠テスト失敗 【適時開示】2026/09/17 の開示情報（夜間更新分）")


# ── 宛先 ────────────────────────────────────────────────────
def test_resolve_recipient_falls_back_to_sender_when_unset_or_empty():
    # GitHub Actions は未登録の secret を空文字列で渡す → 空でも送信元へ送る
    assert gmail_sender.resolve_recipient("me@example.com", None) == "me@example.com"
    assert gmail_sender.resolve_recipient("me@example.com", "") == "me@example.com"
    assert gmail_sender.resolve_recipient("me@example.com", "  ") == "me@example.com"
    assert gmail_sender.resolve_recipient("me@example.com", " you@example.com ") == "you@example.com"


# ── 送信（SMTP は代役。実通信なし）──────────────────────────
class _FakeSMTP:
    """smtplib.SMTP_SSL の代役。instances に生成順で残る。"""
    instances = []
    connect_errors = []      # 生成時に順に送出する例外（空なら成功）
    login_error = None
    send_error = None
    quit_error = None

    def __init__(self, host, port, timeout=None):
        type(self).instances.append(self)
        self.logins, self.sent, self.closed = [], [], False
        if type(self).connect_errors:
            raise type(self).connect_errors.pop(0)

    def login(self, user, password):
        self.logins.append((user, password))
        if type(self).login_error:
            raise type(self).login_error

    def send_message(self, msg):
        if type(self).send_error:
            raise type(self).send_error
        self.sent.append(msg)

    def quit(self):
        if type(self).quit_error:
            raise type(self).quit_error
        self.closed = True

    def close(self):
        self.closed = True


@pytest.fixture
def smtp(monkeypatch):
    class _SMTP(_FakeSMTP):
        instances, connect_errors = [], []
    monkeypatch.setattr(gmail_sender.smtplib, "SMTP_SSL", _SMTP)
    monkeypatch.setattr(gmail_sender.time, "sleep", lambda s: None)
    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("NOTIFY_TO", "")
    return _SMTP


def _sent(smtp):
    return [m for inst in smtp.instances for m in inst.sent]


def test_send_gmail_sends_once_with_normalized_credentials(smtp):
    gmail_sender.send_gmail("<p>本文</p>", D, subject_suffix="（夜間更新分）")
    assert len(smtp.instances) == 1 and len(_sent(smtp)) == 1
    assert smtp.instances[0].logins == [("me@example.com", "abcdefghijklmnop")]   # 表示用の空白を除く
    msg = _sent(smtp)[0]
    assert msg["To"] == "me@example.com"                    # NOTIFY_TO が空 → 送信元へ
    assert smtp.instances[0].closed


def test_send_gmail_ignores_disconnect_error_after_message_accepted(smtp):
    # 受理後の切断エラーを失敗扱いにすると、通知済みフラグが立たず次回の実行が再送してしまう
    smtp.quit_error = gmail_sender.smtplib.SMTPResponseException(451, b"try later")
    gmail_sender.send_gmail("<p>本文</p>", D)
    assert len(_sent(smtp)) == 1


def test_send_gmail_retries_connection_failures_before_sending(smtp):
    smtp.connect_errors[:] = [OSError("network unreachable"), TimeoutError("timed out")]
    gmail_sender.send_gmail("<p>本文</p>", D)
    assert len(smtp.instances) == 3 and len(_sent(smtp)) == 1


def test_send_gmail_gives_up_after_connect_attempts(smtp):
    smtp.connect_errors[:] = [OSError("down")] * gmail_sender.CONNECT_ATTEMPTS
    with pytest.raises(OSError):
        gmail_sender.send_gmail("<p>本文</p>", D)
    assert len(smtp.instances) == gmail_sender.CONNECT_ATTEMPTS and _sent(smtp) == []


def test_send_gmail_does_not_retry_authentication_error(smtp):
    smtp.login_error = gmail_sender.smtplib.SMTPAuthenticationError(535, b"bad credentials")
    with pytest.raises(gmail_sender.smtplib.SMTPAuthenticationError):
        gmail_sender.send_gmail("<p>本文</p>", D)
    assert len(smtp.instances) == 1


def test_send_gmail_does_not_resend_when_send_itself_fails(smtp):
    # 送信中の失敗は受理されたか不明。ここで再送すると二重送信になり得るので 1 回で送出する
    smtp.send_error = gmail_sender.smtplib.SMTPServerDisconnected("lost")
    with pytest.raises(gmail_sender.smtplib.SMTPServerDisconnected):
        gmail_sender.send_gmail("<p>本文</p>", D)
    assert len(smtp.instances) == 1 and smtp.instances[0].closed
