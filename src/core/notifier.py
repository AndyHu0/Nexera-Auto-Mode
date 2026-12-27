"""統一通知推播模組：支援 Discord Webhook 與 Telegram Bot 任務執行總結推播。"""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import Optional
import urllib.error
import urllib.parse
import urllib.request

from src.models import AppSettings, TaskConfig, TaskStatus, now_str

logger = logging.getLogger(__name__)

_TELEGRAM_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
_URL_SECRET_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_TG_BOT_SECRET_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+", re.IGNORECASE)


def _redact_secrets(text: object, secrets: tuple[str, ...] = ()) -> str:
    """遮蔽錯誤訊息中的 webhook URL、bot token 與任意網址，避免機密寫入日誌。"""
    cleaned = str(text or "")
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "<redacted>")
    cleaned = _TG_BOT_SECRET_RE.sub("bot<redacted>", cleaned)
    cleaned = _URL_SECRET_RE.sub("<redacted-url>", cleaned)
    return cleaned


_EMBED_COLORS: dict[TaskStatus, int] = {
    TaskStatus.SUCCESS: 0x22C55E,
    TaskStatus.FAILED: 0xEF4444,
    TaskStatus.TIMEOUT: 0xF97316,
    TaskStatus.STOPPED: 0x94A3B8,
}


def format_duration(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    mins, rem = divmod(sec, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours} 小時 {mins} 分 {rem} 秒"
    if mins > 0:
        return f"{mins} 分 {rem} 秒"
    return f"{rem} 秒"


def send_discord_webhook(
    webhook_url: str,
    title: str,
    description: str,
    color: int = 0x3B82F6,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    url = (webhook_url or "").strip()
    if not url:
        return False, "未設定 Discord Webhook URL。"
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        return False, "Discord Webhook URL 格式無效（不可包含空白或控制字元）。"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return False, "Discord Webhook URL 必須為有效的 https:// 網址。"
    payload = {
        "username": "Nexora",
        "embeds": [
            {
                "title": title,
                "description": description,
                "color": color,
                "footer": {"text": f"Nexora · {now_str()}"},
            }
        ],
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Nexora",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return True, "Discord 通知發送成功。"
            return False, f"Discord 回應異常狀態碼：{resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"Discord Webhook 發送失敗（HTTP {exc.code}）。"
    except urllib.error.URLError as exc:
        return False, f"無法連線至 Discord：{_redact_secrets(exc.reason, (url,))}"
    except Exception as exc:
        return False, f"Discord 發送發生例外（{type(exc).__name__}）：{_redact_secrets(exc, (url,))}"


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()
    if not token or not cid:
        return False, "未完整填寫 Telegram Bot Token 與 Chat ID。"
    if not _TELEGRAM_TOKEN_RE.match(token):
        return False, "Telegram Bot Token 格式無效（預期格式為 數字:權杖字串）。"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": cid, "text": text}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Nexora",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            if body.get("ok"):
                return True, "Telegram 通知發送成功。"
            return False, f"Telegram API 錯誤：{_redact_secrets(body.get('description', '未知錯誤'), (token, url))}"
    except urllib.error.HTTPError as exc:
        return False, f"Telegram 發送失敗（HTTP {exc.code}）。"
    except urllib.error.URLError as exc:
        return False, f"無法連線至 Telegram：{_redact_secrets(exc.reason, (token, url))}"
    except Exception as exc:
        return False, f"Telegram 發送發生例外（{type(exc).__name__}）：{_redact_secrets(exc, (token, url))}"


class Notifier:
    """根據應用程式設定非同步推送任務結果至 Discord 與 Telegram。"""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings

    def has_any_channel(self) -> bool:
        return bool(
            self.settings.discord_webhook_url.strip()
            or (self.settings.telegram_bot_token.strip() and self.settings.telegram_chat_id.strip())
        )

    def should_notify(self, status: TaskStatus) -> bool:
        if not self.has_any_channel():
            return False
        if status == TaskStatus.SUCCESS:
            return bool(self.settings.notify_on_success)
        if status in {TaskStatus.FAILED, TaskStatus.TIMEOUT}:
            return bool(self.settings.notify_on_failure)
        return False

    def notify_task_result_async(
        self,
        task: TaskConfig,
        status: TaskStatus,
        exit_code: Optional[int],
        elapsed_seconds: float,
        reason: str = "",
    ) -> None:
        if not self.should_notify(status):
            return

        icon = {
            TaskStatus.SUCCESS: "✅",
            TaskStatus.FAILED: "❌",
            TaskStatus.TIMEOUT: "⏱️",
        }.get(status, "ℹ️")
        title = f"{icon} [{task.game}] {task.name} — {status.label}"
        mode = task.active_mode()
        mode_line = f"模式：{mode.label}\n" if mode else ""
        code_line = f"退出碼：{exit_code}\n" if exit_code is not None else ""
        cleaned_reason = (reason or "").strip()
        if cleaned_reason:
            reason_line = f"原因：{cleaned_reason}\n"
        elif status == TaskStatus.TIMEOUT:
            reason_line = f"（觸發 {task.timeout_minutes} 分鐘 Watchdog 上限）\n"
        else:
            reason_line = ""
        description = (
            f"狀態：{status.label}\n"
            f"{reason_line}"
            f"{mode_line}"
            f"{code_line}"
            f"耗時：{format_duration(elapsed_seconds)}"
        )
        color = _EMBED_COLORS.get(status, 0x3B82F6)
        discord_url = self.settings.discord_webhook_url.strip()
        tg_token = self.settings.telegram_bot_token.strip()
        tg_chat_id = self.settings.telegram_chat_id.strip()

        def _worker() -> None:
            # 只記錄結果訊息，不記錄 webhook 網址或 bot token
            if discord_url:
                ok, msg = send_discord_webhook(discord_url, title, description, color=color)
                (logger.info if ok else logger.warning)("任務「%s」Discord 通知：%s", task.name, msg)
            if tg_token and tg_chat_id:
                ok, msg = send_telegram_message(tg_token, tg_chat_id, f"{title}\n{description}\n時間：{now_str()}")
                (logger.info if ok else logger.warning)("任務「%s」Telegram 通知：%s", task.name, msg)

        threading.Thread(target=_worker, name=f"Notify-{task.id}", daemon=True).start()
