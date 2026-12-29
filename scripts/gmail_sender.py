"""Gmail 送信"""

import os
import smtplib
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import date

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SMTP_TIMEOUT = 30
# 接続・ログインの試行回数と、失敗後の待機（秒）。メール本体を渡す前の段階だけ再試行する。
CONNECT_ATTEMPTS = 3
CONNECT_BACKOFF = 5.0


def build_subject(target_date: date, subject_suffix: str = "", subject_prefix: str = "") -> str:
    """メール件名を組み立てる（純粋関数）。"""
    return f"{subject_prefix}【適時開示】{target_date:%Y/%m/%d} の開示情報{subject_suffix}"


def resolve_recipient(sender: str, notify_to: str | None) -> str:
    """宛先を決める。NOTIFY_TO が未設定・空なら送信元へ送る。

    GitHub Actions では未登録の secret も空文字列の環境変数として渡るため、
    「キーが無い時だけ既定値」では宛先が空になり送信に失敗する。
    """
    return (notify_to or "").strip() or sender


def _connect(sender: str, password: str) -> smtplib.SMTP_SSL:
    """SMTP へ接続してログインする。一時的な失敗は CONNECT_ATTEMPTS 回まで再試行する。

    この段階ではまだメールを渡していないので、再試行しても二重送信にならない。
    認証エラー（パスワード誤り等）は再試行しても直らないため即座に送出する。
    """
    for attempt in range(CONNECT_ATTEMPTS):
        server = None
        try:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT)
            server.login(sender, password)
            return server
        except smtplib.SMTPAuthenticationError:
            _close_quietly(server)
            raise
        except OSError as e:   # smtplib.SMTPException も OSError の派生
            _close_quietly(server)
            if attempt == CONNECT_ATTEMPTS - 1:
                raise
            print(f"  SMTP connect/login failed ({type(e).__name__}: {e}); retrying "
                  f"({attempt + 1}/{CONNECT_ATTEMPTS - 1})")
            time.sleep(CONNECT_BACKOFF * (attempt + 1))
    raise AssertionError("unreachable")


def _close_quietly(server) -> None:
    """接続を閉じる。失敗しても無視する（閉じ損ねても送信結果には影響しない）。"""
    if server is None:
        return
    try:
        server.quit()
    except Exception:
        try:
            server.close()
        except Exception:
            pass


def send_gmail(html_body: str, target_date: date, subject_suffix: str = "",
               subject_prefix: str = "") -> None:
    """Gmail でHTML形式のメールを送信する"""
    sender = os.environ["GMAIL_ADDRESS"]
    # Google のアプリパスワードは4文字ごとに空白を挟んで表示される。そのまま貼られていても通す。
    password = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "")
    recipient = resolve_recipient(sender, os.environ.get("NOTIFY_TO"))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = build_subject(target_date, subject_suffix, subject_prefix)
    msg["From"] = sender
    msg["To"] = recipient

    # テキストフォールバック
    text_part = MIMEText(
        f"{target_date:%Y/%m/%d} の適時開示情報です。HTML表示に対応したメーラーでご覧ください。",
        "plain",
        "utf-8",
    )
    html_part = MIMEText(html_body, "html", "utf-8")

    msg.attach(text_part)
    msg.attach(html_part)

    print(f"  Sending email to {recipient}...")
    server = _connect(sender, password)
    try:
        server.send_message(msg)
    except BaseException:
        _close_quietly(server)
        raise
    # ここまで来ればサーバはメールを受理済み。切断時のエラーで「送信失敗」にすると、
    # 通知済みフラグが立たず次回の実行が同じメールをもう一度送ってしまう。
    _close_quietly(server)

    print("  Email sent successfully.")
