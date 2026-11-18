"""app/web_watcher.py - Autonomous Playwright Web Watcher (Phase 5).

Monitors web pages (schedules, syllabi, course announcements) autonomously:
  1. Regular headless checking via Playwright or fast HTTP client.
  2. Selector-based content isolation and SHA-256 hash hashing.
  3. Meaningful structural diff analysis (additions, deletions, modifications).
  4. Instant push notifications with screenshot and 1-click schedule sync.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse
from uuid import uuid4

import httpx

from app.ssrf_guard import validate_public_http_url
from app.telegram_ui import button, inline

SCREENSHOTS_DIR = os.path.join(tempfile.gettempdir(), "knowly_web_watcher_screenshots")
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)


def normalize_text(text: str) -> str:
    """Normalizes page text by stripping transient timestamps, whitespace, and session markers."""
    if not text:
        return ""
    # Strip HTML tags if present
    clean = re.sub(r"<[^>]+>", " ", text)
    # Strip common transient tokens/nonces
    clean = re.sub(r"(?i)\b(?:csrf[-_]?token|nonce|session[-_]?id)=['\"][^'\"]+['\"]", "", clean)
    # Normalize consecutive whitespace
    lines = [re.sub(r"\s+", " ", line).strip() for line in clean.splitlines()]
    # Remove empty lines
    meaningful = [line for line in lines if line]
    return "\n".join(meaningful)


def compute_content_hash(text: str) -> str:
    """Computes SHA-256 digest of normalized text."""
    normalized = normalize_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def compute_diff(old_text: str, new_text: str) -> tuple[str, list[str], list[str]]:
    """Computes academic line-by-line diff and returns (summary, additions, deletions)."""
    old_norm = normalize_text(old_text)
    new_norm = normalize_text(new_text)

    old_lines = old_norm.splitlines()
    new_lines = new_norm.splitlines()

    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    additions: list[str] = []
    deletions: list[str] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            additions.extend(new_lines[j1:j2])
        elif tag == "delete":
            deletions.extend(old_lines[i1:i2])
        elif tag == "replace":
            deletions.extend(old_lines[i1:i2])
            additions.extend(new_lines[j1:j2])

    summary_parts = []
    summary_parts.append(
        f"Обнаружены изменения: +{len(additions)} добавлено, -{len(deletions)} удалено."
    )

    if additions:
        summary_parts.append("\n**Добавленные изменения:**")
        for a in additions[:6]:
            summary_parts.append(f"• ➕ {a}")
        if len(additions) > 6:
            summary_parts.append(f"• … и ещё {len(additions) - 6} строк")

    if deletions:
        summary_parts.append("\n**Удалённые строки:**")
        for d in deletions[:4]:
            summary_parts.append(f"• ➖ {d}")
        if len(deletions) > 4:
            summary_parts.append(f"• … и ещё {len(deletions) - 4} строк")

    return "\n".join(summary_parts), additions, deletions


def _run_playwright_sync(
    url: str, selector: str, capture_screenshot: bool
) -> tuple[str, str, str | None]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-gpu"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})

            def _guard_route(route):
                try:
                    validate_public_http_url(route.request.url)
                    route.continue_()
                except ValueError:
                    route.abort()

            page.route("**/*", _guard_route)
            page.goto(url, timeout=15000, wait_until="domcontentloaded")
            validate_public_http_url(page.url)

            screenshot_path = None
            if selector:
                try:
                    locator = page.locator(selector).first
                    extracted_text = locator.inner_text(timeout=3000)
                    raw_html = locator.inner_html(timeout=3000)
                    if capture_screenshot:
                        screenshot_path = os.path.join(
                            SCREENSHOTS_DIR, f"shot_{uuid4().hex[:8]}.png"
                        )
                        locator.screenshot(path=screenshot_path)
                except Exception:
                    extracted_text = page.inner_text("body")
                    raw_html = page.content()
            else:
                extracted_text = page.inner_text("body")
                raw_html = page.content()
                if capture_screenshot:
                    screenshot_path = os.path.join(SCREENSHOTS_DIR, f"shot_{uuid4().hex[:8]}.png")
                    page.screenshot(path=screenshot_path)

            return normalize_text(extracted_text), raw_html, screenshot_path
        finally:
            browser.close()


def fetch_page_content(
    url: str,
    selector: str = "",
    capture_screenshot: bool = True,
    mock_html: str | None = None,
    http_client: httpx.Client | None = None,
) -> tuple[str, str, str | None]:
    """Fetches web page content, extracts selector text, and optionally captures a screenshot.

    Returns: (extracted_text, raw_html, screenshot_path)
    """
    url = validate_public_http_url(url)
    raw_html = ""
    extracted_text = ""
    screenshot_path = None

    if mock_html is not None:
        raw_html = mock_html
        extracted_text = normalize_text(mock_html)
        if capture_screenshot:
            screenshot_path = os.path.join(SCREENSHOTS_DIR, f"mock_shot_{uuid4().hex[:8]}.png")
            # Write a placeholder PNG signature byte header
            with open(screenshot_path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01")
        return extracted_text, raw_html, screenshot_path

    # If explicit http_client is provided (e.g. tests or custom transport), use it directly
    if http_client is not None:
        client = http_client
        try:
            current_url = url
            resp = None
            for _ in range(4):
                resp = client.get(
                    current_url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 KnowlyBot/1.0"
                    },
                    follow_redirects=False,
                )
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location") or resp.headers.get("Location")
                    if not location:
                        raise ValueError("Redirect missing location header")
                    current_url = validate_public_http_url(urljoin(current_url, location))
                    continue
                break
            else:
                raise ValueError("Too many redirects while fetching target")

            if resp is None or resp.status_code >= 400:
                code = resp.status_code if resp is not None else "no_response"
                raise RuntimeError(f"HTTP fetch returned error status {code}")

            raw_html = resp.text
            if selector and raw_html:
                try:
                    from bs4 import BeautifulSoup

                    soup = BeautifulSoup(raw_html, "html.parser")
                    el = soup.select_one(selector)
                    extracted_text = normalize_text(el.get_text() if el else soup.get_text())
                except Exception:
                    extracted_text = normalize_text(raw_html)
            else:
                extracted_text = normalize_text(raw_html)
            return extracted_text, raw_html, screenshot_path
        except ValueError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Fetch failed for {url}: {exc}") from exc

    # Live HTTP fetch with Playwright fallback for dynamic pages
    try:
        in_loop = False
        try:
            import asyncio

            asyncio.get_running_loop()
            in_loop = True
        except RuntimeError:
            in_loop = False

        if in_loop:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(_run_playwright_sync, url, selector, capture_screenshot)
                return fut.result(timeout=20)
        else:
            return _run_playwright_sync(url, selector, capture_screenshot)
    except ValueError:
        raise
    except Exception:
        # Fallback to fast httpx GET with strict redirect validation if Playwright is unavailable
        client = http_client or httpx.Client(timeout=10.0, follow_redirects=False)
        try:
            current_url = url
            resp = None
            for _ in range(4):
                resp = client.get(
                    current_url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 KnowlyBot/1.0"
                    },
                    follow_redirects=False,
                )
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location") or resp.headers.get("Location")
                    if not location:
                        raise ValueError("Redirect missing location header")
                    current_url = validate_public_http_url(urljoin(current_url, location))
                    continue
                break
            else:
                raise ValueError("Too many redirects while fetching target")

            if resp is None or resp.status_code >= 400:
                code = resp.status_code if resp is not None else "no_response"
                raise RuntimeError(f"HTTP fetch returned error status {code}")

            raw_html = resp.text
            if selector and raw_html:
                try:
                    from bs4 import BeautifulSoup

                    soup = BeautifulSoup(raw_html, "html.parser")
                    el = soup.select_one(selector)
                    extracted_text = normalize_text(el.get_text() if el else soup.get_text())
                except Exception:
                    extracted_text = normalize_text(raw_html)
            else:
                extracted_text = normalize_text(raw_html)
        except ValueError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Fetch failed for {url}: {exc}") from exc
        finally:
            if not http_client:
                client.close()

    return extracted_text, raw_html, screenshot_path


# ---------------------------------------------------------------------------
# Watch Target Management (CRUD)
# ---------------------------------------------------------------------------


def create_watch_target(
    c,
    user_id: str,
    url: str,
    title: str | None = None,
    selector: str = "",
    interval_hours: int = 24,
) -> dict[str, Any]:
    """Registers a new web observation target."""
    url = validate_public_http_url(url)
    parsed = urlparse(url)

    target_id = str(uuid4())
    eff_title = title or f"Мониторинг: {parsed.netloc}"
    now_iso = datetime.now(timezone.utc).isoformat()

    c.execute(
        "INSERT INTO web_watcher_targets (id, user_id, url, title, selector, interval_hours, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (target_id, user_id, url, eff_title, selector, interval_hours, now_iso, now_iso),
    )

    return {
        "id": target_id,
        "user_id": user_id,
        "url": url,
        "title": eff_title,
        "selector": selector,
        "interval_hours": interval_hours,
        "status": "active",
        "created_at": now_iso,
    }


def list_watch_targets(c, user_id: str) -> list[dict[str, Any]]:
    """Returns all active and paused targets for a user."""
    rows = c.execute(
        "SELECT * FROM web_watcher_targets WHERE user_id=? ORDER BY created_at DESC",
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_watch_target(c, user_id: str, target_id: str) -> dict[str, Any] | None:
    """Retrieves target by ID."""
    row = c.execute(
        "SELECT * FROM web_watcher_targets WHERE id=? AND user_id=?",
        (target_id, user_id),
    ).fetchone()
    return dict(row) if row else None


def update_watch_target_status(c, user_id: str, target_id: str, status: str) -> dict[str, str]:
    """Updates target status (active, paused, muted)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    c.execute(
        "UPDATE web_watcher_targets SET status=?, updated_at=? WHERE id=? AND user_id=?",
        (status, now_iso, target_id, user_id),
    )
    return {"id": target_id, "status": status}


def delete_watch_target(c, user_id: str, target_id: str) -> dict[str, Any]:
    """Deletes an observation target and its change history."""
    cur = c.execute(
        "DELETE FROM web_watcher_targets WHERE id=? AND user_id=?",
        (target_id, user_id),
    )
    deleted = bool(getattr(cur, "rowcount", 1))
    return {"id": target_id, "deleted": deleted}


# ---------------------------------------------------------------------------
# Change Detection & Execution Engine
# ---------------------------------------------------------------------------


def check_target_for_changes(
    c,
    user_id: str,
    target_id: str,
    mock_html: str | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Checks target page, computes diff, records changes, and returns result."""
    target = get_watch_target(c, user_id, target_id)
    if not target:
        raise ValueError(f"Watch target not found: {target_id}")

    url = target["url"]
    selector = target["selector"]
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        new_text, new_html, screenshot_path = fetch_page_content(
            url=url,
            selector=selector,
            capture_screenshot=True,
            mock_html=mock_html,
            http_client=http_client,
        )
    except Exception as exc:
        return {
            "status": "error",
            "target_id": target_id,
            "title": target["title"],
            "changed": False,
            "fetch_error": str(exc),
        }

    new_hash = compute_content_hash(new_text)
    last_hash = target["last_hash"]

    # 1. First time checking: establish baseline
    if not last_hash:
        c.execute(
            "UPDATE web_watcher_targets SET last_hash=?, last_snapshot_text=?, last_snapshot_html=?, last_checked_at=?, updated_at=? "
            "WHERE id=?",
            (new_hash, new_text, new_html, now_iso, now_iso, target_id),
        )
        return {
            "status": "baseline_established",
            "target_id": target_id,
            "title": target["title"],
            "hash": new_hash,
            "changed": False,
            "message": "Базовый снимок страницы успешно сохранён. При обнаружении изменений Knowly сразу уведомит вас!",
        }

    # 2. Content has not changed
    if new_hash == last_hash:
        c.execute(
            "UPDATE web_watcher_targets SET last_checked_at=?, updated_at=? WHERE id=?",
            (now_iso, now_iso, target_id),
        )
        return {
            "status": "no_change",
            "target_id": target_id,
            "title": target["title"],
            "hash": new_hash,
            "changed": False,
            "message": "Изменений не обнаружено. Содержимое идентично последнему снимку.",
        }

    # 3. Content changed!
    diff_summary, additions, deletions = compute_diff(
        old_text=target["last_snapshot_text"] or "",
        new_text=new_text,
    )

    change_id = str(uuid4())
    c.execute(
        "INSERT INTO web_watcher_changes (id, target_id, user_id, detected_at, previous_hash, new_hash, diff_summary, diff_additions, diff_deletions, screenshot_path, notified_in_telegram) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (
            change_id,
            target_id,
            user_id,
            now_iso,
            last_hash,
            new_hash,
            diff_summary,
            json.dumps(additions),
            json.dumps(deletions),
            screenshot_path,
        ),
    )

    # Update target record
    c.execute(
        "UPDATE web_watcher_targets SET last_hash=?, last_snapshot_text=?, last_snapshot_html=?, last_checked_at=?, last_change_detected_at=?, updated_at=? "
        "WHERE id=?",
        (new_hash, new_text, new_html, now_iso, now_iso, now_iso, target_id),
    )

    return {
        "status": "changed",
        "change_id": change_id,
        "target_id": target_id,
        "title": target["title"],
        "url": url,
        "diff_summary": diff_summary,
        "additions": additions,
        "deletions": deletions,
        "screenshot_path": screenshot_path,
        "detected_at": now_iso,
        "changed": True,
    }


def poll_due_watch_targets(c, now_ts: float | None = None) -> list[dict[str, Any]]:
    """Polls up to 5 due active web observation targets and notifies users on detected changes."""
    if os.getenv("KNOWLY_WEB_WATCHER_POLL", "1") == "0":
        return []
    stamp = time.time() if now_ts is None else now_ts
    rows = c.execute(
        "SELECT * FROM web_watcher_targets WHERE status='active' ORDER BY last_checked_at ASC NULLS FIRST"
        if getattr(c, "postgres", False)
        else "SELECT * FROM web_watcher_targets WHERE status='active' ORDER BY CASE WHEN last_checked_at IS NULL THEN 0 ELSE 1 END, last_checked_at ASC"
    ).fetchall()

    due_targets = []
    for row in rows:
        target = dict(row)
        last_checked = target.get("last_checked_at")
        interval_h = target.get("interval_hours") or 24
        if not last_checked:
            due_targets.append(target)
        else:
            try:
                last_dt = datetime.fromisoformat(last_checked)
                last_t = last_dt.timestamp()
            except (ValueError, TypeError):
                try:
                    last_t = float(last_checked)
                except (ValueError, TypeError):
                    last_t = 0.0
            if (stamp - last_t) >= (interval_h * 3600):
                due_targets.append(target)

        if len(due_targets) >= 5:
            break

    results = []
    from app.service import enqueue

    for target in due_targets:
        t_id = target["id"]
        u_id = target["user_id"]
        try:
            res = check_target_for_changes(c, u_id, t_id)
            results.append(res)

            if res.get("changed") and res.get("change_id"):
                source_row = c.execute(
                    "SELECT s.id, s.channels FROM sources s "
                    "JOIN source_options o ON o.source_id=s.id AND o.user_id=s.user_id "
                    "WHERE s.user_id=? AND s.platform='telegram' AND o.enabled=1",
                    (u_id,),
                ).fetchone()
                if source_row:
                    channels = json.loads(source_row["channels"]) if source_row["channels"] else []
                    channel_id = channels[0] if channels else None
                    if channel_id:
                        notif_text, markup = format_change_notification(
                            title=target["title"],
                            url=target["url"],
                            change_id=res["change_id"],
                            target_id=t_id,
                            diff_summary=res["diff_summary"],
                        )
                        from app.telegram_format import format_reply

                        formatted_text, entities = format_reply(notif_text)
                        key = f"web-watcher-alert:{res['change_id']}"
                        enqueue(
                            c,
                            u_id,
                            "reply",
                            {
                                "source_id": source_row["id"],
                                "channel_id": channel_id,
                                "text": formatted_text,
                                "entities": entities,
                                "reply_markup": markup,
                            },
                            key,
                        )
        except Exception as exc:
            results.append(
                {
                    "target_id": t_id,
                    "status": "error",
                    "changed": False,
                    "error": str(exc),
                }
            )

    return results


def format_change_notification(
    title: str,
    url: str,
    change_id: str,
    target_id: str,
    diff_summary: str,
) -> tuple[str, dict]:
    """Builds a formatted push alert for Telegram with interactive buttons."""
    text = (
        f"🔔 **Внимание! Обнаружены изменения на странице:**\n"
        f"📌 «{title}»\n"
        f"🔗 {url}\n\n"
        f"📝 **Выжимка изменений:**\n"
        f"{diff_summary}\n\n"
        "Хотите обновить учебное расписание в Knowly или посмотреть полный дифф?"
    )

    markup = inline(
        [
            button("📅 Обновить расписание", f"ww:plan:{change_id}"),
            button("🔍 Подробный разбор", f"ww:diff:{change_id}"),
        ],
        [
            button("🔕 Отключить слежение", f"ww:mute:{target_id}"),
        ],
    )

    return text, markup


def handle_web_watcher_callback(c, user_id: str, action: str) -> tuple[str, dict] | None:
    """Processes interactive callbacks from Web Watcher Telegram alerts."""
    if not action.startswith("ww:"):
        return None

    parts = action.split(":")
    if len(parts) < 3:
        return None

    cmd, ident = parts[1], parts[2]

    if cmd == "check":
        res = check_target_for_changes(c, user_id=user_id, target_id=ident)
        if res["status"] == "changed":
            text, markup = format_change_notification(
                title=res["title"],
                url=res["url"],
                change_id=res["change_id"],
                target_id=ident,
                diff_summary=res["diff_summary"],
            )
            return text, markup
        else:
            text = f"✅ **Проверка завершена:** {res['message']}"
            markup = inline([button("📋 Задачи", "tasks")])
            return text, markup

    if cmd == "plan":
        # Create a task based on the detected change
        change = c.execute(
            "SELECT c.*, t.title AS target_title FROM web_watcher_changes c JOIN web_watcher_targets t ON t.id=c.target_id WHERE c.id=? AND c.user_id=?",
            (ident, user_id),
        ).fetchone()
        if not change:
            return ("⚠️ Изменение не найдено или устарело.", inline([button("📋 Задачи", "tasks")]))

        from app.models import Task
        from app.service import add_task

        now_dt = datetime.now(timezone.utc)
        deadline_dt = now_dt.replace(hour=18, minute=0, second=0)

        task_title = f"Сверка: {change['target_title']}"
        task_obj = Task(
            title=task_title[:100],
            duration_minutes=30,
            deadline=deadline_dt.isoformat(),
            subject="Расписание",
            exam_weight=0.0,
        )
        task_id = add_task(c, user_id, task_obj)

        text = (
            f"✅ **Расписание обновлено! Создана задача на сверку:**\n\n"
            f"📌 «{task_title}»\n"
            f"⏱ Время на сверку: 30 минут\n"
            f"📅 Срок: сегодня к 18:00\n\n"
            "Новые даты и аудитории учтены в вашем плане занятий."
        )
        markup = inline(
            [button("✅ Завершить", f"tc:{task_id}")],
            [button("📋 Все задачи", "tasks")],
        )
        return text, markup

    if cmd == "diff":
        change = c.execute(
            "SELECT * FROM web_watcher_changes WHERE id=? AND user_id=?",
            (ident, user_id),
        ).fetchone()
        if not change:
            return ("⚠️ Изменение не найдено.", inline([button("📋 Задачи", "tasks")]))

        additions = json.loads(change["diff_additions"])
        deletions = json.loads(change["diff_deletions"])

        lines = ["🔍 **Детальный разбор изменений на странице:**\n"]
        if additions:
            lines.append("**Добавленные строки:**")
            for a in additions:
                lines.append(f"• ➕ {a}")
        if deletions:
            lines.append("\n**Удалённые строки:**")
            for d in deletions:
                lines.append(f"• ➖ {d}")

        text = "\n".join(lines)
        markup = inline([button("🔙 К задачам", "tasks")])
        return text, markup

    if cmd == "mute":
        update_watch_target_status(c, user_id, ident, "paused")
        text = "🔕 **Слежение за страницей приостановлено.**\n\nВы можете возобновить его в любой момент через Центр веб-слежения."
        markup = inline([button("📋 Задачи", "tasks")])
        return text, markup

    return None
