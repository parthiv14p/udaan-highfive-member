from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import db_conn, get_cfg, set_cfg

IST_TZ = timezone(timedelta(hours=5, minutes=30))
_TICK_LOCK = threading.Lock()
_SCHEDULER_STARTED = False
_SCHEDULER_LOCK = threading.Lock()


def now_ist() -> datetime:
    return datetime.now(IST_TZ)


def iso_ist(dt: datetime | None = None) -> str:
    cur = dt or now_ist()
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=IST_TZ)
    return cur.astimezone(IST_TZ).strftime("%Y-%m-%dT%H:%M")


def parse_ist_dt(raw: str | None) -> datetime | None:
    txt = (raw or "").strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(txt[:19], fmt).replace(tzinfo=IST_TZ)
        except ValueError:
            continue
    return None


def format_ist_short(raw: str | None) -> str:
    dt = parse_ist_dt(raw)
    if not dt:
        return (raw or "").strip()
    return dt.strftime("%d %b · %I:%M %p").lstrip("0")


def enrich_schedule_row(row: dict[str, Any], cur: datetime | None = None) -> dict[str, Any]:
    out = dict(row)
    now = cur or now_ist()
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST_TZ)
    start_dt = parse_ist_dt(out.get("start_at"))
    out["start_display"] = format_ist_short(out.get("start_at")) if start_dt else ""
    out["status_tag"] = ""
    out["status_label"] = ""
    out["minutes_to_start"] = None

    if start_dt:
        diff_min = (start_dt - now).total_seconds() / 60.0
        out["minutes_to_start"] = int(round(diff_min))
        if -90 <= diff_min <= 0:
            out["status_tag"] = "now"
            out["status_label"] = "Happening Now"
        elif 0 < diff_min <= 60:
            out["status_tag"] = "soon"
            mins = max(1, int(round(diff_min)))
            out["status_label"] = f"Starts in {mins} min"
        elif diff_min > 60:
            out["status_tag"] = "upcoming"
            out["status_label"] = "Upcoming"
        else:
            out["status_tag"] = "done"
            out["status_label"] = "Completed"
    return out


def get_or_create_vapid_keys() -> tuple[str, str]:
    """Return persistent (public_key_b64url, private_key_pem) for Web Push VAPID auth."""
    env_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    env_priv = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if env_pub and env_priv:
        return env_pub, env_priv

    saved_pub = get_cfg("vapid_public_key", "").strip()
    saved_priv = get_cfg("vapid_private_key_pem", "").strip()
    if saved_pub and saved_priv:
        return saved_pub, saved_priv

    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

        priv = ec.generate_private_key(ec.SECP256R1())
        priv_pem = priv.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("utf-8")
        raw_pub = priv.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("ascii")
        set_cfg("vapid_public_key", pub_b64)
        set_cfg("vapid_private_key_pem", priv_pem)
        return pub_b64, priv_pem
    except Exception:
        return "", ""


def _build_vapid_signer(priv_pem: str) -> Any:
    try:
        from py_vapid import Vapid

        if "BEGIN " in priv_pem:
            return Vapid.from_pem(priv_pem.encode("utf-8"))
        return priv_pem
    except Exception:
        return priv_pem


def dispatch_push_to_subscriptions(
    subs: list[dict[str, Any]],
    title: str,
    body: str,
    url: str = "/alerts",
    tag: str = "udaan-alert",
) -> int:
    """Send Web Push notification via pywebpush to each subscription dict. Returns success count."""
    if not subs:
        return 0
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return 0

    pub_b64, priv_pem = get_or_create_vapid_keys()
    if not pub_b64 or not priv_pem:
        return 0

    vapid_key = _build_vapid_signer(priv_pem)
    subject = os.environ.get("VAPID_SUBJECT", "").strip() or "mailto:parthiv@udaanhighfive.org"
    payload = json.dumps(
        {
            "title": str(title or "UDAAN : HIGH FIVE")[:120],
            "body": str(body or "")[:240],
            "url": url or "/alerts",
            "tag": tag or "udaan-alert",
            "icon": "/static/icons/udaan-192.png",
        }
    )

    sent = 0
    dead_endpoints: list[str] = []
    for sub in subs:
        endpoint = str(sub.get("endpoint") or "").strip()
        p256dh = str(sub.get("p256dh") or "").strip()
        auth = str(sub.get("auth") or "").strip()
        if not (endpoint and p256dh and auth):
            continue
        sub_info = {
            "endpoint": endpoint,
            "keys": {"p256dh": p256dh, "auth": auth},
        }
        try:
            webpush(
                subscription_info=sub_info,
                data=payload,
                vapid_private_key=vapid_key,
                vapid_claims={"sub": subject},
                ttl=3600,
            )
            sent += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                dead_endpoints.append(endpoint)
        except Exception:
            pass

    if dead_endpoints:
        with db_conn() as con:
            for ep in dead_endpoints:
                con.execute("DELETE FROM mc_push_subscriptions WHERE endpoint = ?", (ep,))
    return sent


def dispatch_push_to_all(title: str, body: str, url: str = "/alerts", tag: str = "udaan-alert") -> int:
    with db_conn() as con:
        subs = [dict(r) for r in con.execute("SELECT endpoint, p256dh, auth FROM mc_push_subscriptions").fetchall()]
    return dispatch_push_to_subscriptions(subs, title=title, body=body, url=url, tag=tag)


def dispatch_push_to_phone(phone_digits: str, title: str, body: str, url: str = "/alerts") -> int:
    with db_conn() as con:
        subs = [
            dict(r)
            for r in con.execute(
                "SELECT endpoint, p256dh, auth FROM mc_push_subscriptions WHERE phone_digits = ?",
                (phone_digits,),
            ).fetchall()
        ]
    return dispatch_push_to_subscriptions(subs, title=title, body=body, url=url, tag="udaan-test")


def _insert_sent_notification(
    con: Any,
    title: str,
    body: str,
    category: str = "Conference",
    link_url: str = "/alerts",
    schedule_id: int | None = None,
    sent_iso: str | None = None,
) -> int:
    ts = sent_iso or iso_ist()
    row = con.execute(
        """
        INSERT INTO mc_notifications(title, body, category, link_url, schedule_id, scheduled_for, status, sent_at, push_sent_count, created_at)
        VALUES(?, ?, ?, ?, ?, ?, 'sent', ?, 0, ?)
        RETURNING id
        """,
        (title[:120], body[:280], category, link_url, schedule_id, ts, ts, ts),
    ).fetchone()
    return int(row["id"])


def send_immediate_notification(
    title: str,
    body: str,
    category: str = "Conference",
    link_url: str = "/alerts",
    schedule_id: int | None = None,
) -> tuple[int, int]:
    ts = iso_ist()
    with db_conn() as con:
        nid = _insert_sent_notification(con, title, body, category, link_url, schedule_id, ts)
    pushed = dispatch_push_to_all(title, body, url=link_url, tag=f"udaan-{nid}")
    if pushed:
        with db_conn() as con:
            con.execute("UPDATE mc_notifications SET push_sent_count = ? WHERE id = ?", (pushed, nid))
    return nid, pushed


def schedule_notification(
    title: str,
    body: str,
    scheduled_for: str,
    category: str = "Conference",
    link_url: str = "/alerts",
    schedule_id: int | None = None,
) -> int:
    created = iso_ist()
    dt = parse_ist_dt(scheduled_for)
    norm_sched = iso_ist(dt) if dt else scheduled_for.strip()[:16]
    with db_conn() as con:
        row = con.execute(
            """
            INSERT INTO mc_notifications(title, body, category, link_url, schedule_id, scheduled_for, status, sent_at, push_sent_count, created_at)
            VALUES(?, ?, ?, ?, ?, ?, 'scheduled', NULL, 0, ?)
            RETURNING id
            """,
            (title[:120], body[:280], category, link_url, schedule_id, norm_sched, created),
        ).fetchone()
        nid = int(row["id"])
    if dt and dt <= now_ist():
        run_notification_tick()
    return nid


def run_notification_tick(now: datetime | None = None) -> dict[str, int]:
    """Check due scheduled notifications and itinerary pre/live alerts and deliver to phones."""
    cur = now or now_ist()
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=IST_TZ)
    cur_str = cur.astimezone(IST_TZ).strftime("%Y-%m-%dT%H:%M")

    dispatched: list[tuple[int, str, str, str]] = []
    with _TICK_LOCK:
        with db_conn() as con:
            # 1. Explicit scheduled notifications that are now due
            due_rows = [
                dict(r)
                for r in con.execute(
                    "SELECT id, title, body, link_url, scheduled_for FROM mc_notifications WHERE status = 'scheduled' ORDER BY scheduled_for, id"
                ).fetchall()
            ]
            for nr in due_rows:
                sched_dt = parse_ist_dt(nr.get("scheduled_for"))
                if sched_dt and sched_dt <= cur:
                    nid = int(nr["id"])
                    con.execute(
                        "UPDATE mc_notifications SET status = 'sent', sent_at = ? WHERE id = ? AND status = 'scheduled'",
                        (cur_str, nid),
                    )
                    dispatched.append((nid, nr["title"], nr["body"], nr.get("link_url") or "/alerts"))

            # 2. Automatic Itinerary / Meeting / Conference reminders from mc_schedule
            sched_rows = [dict(r) for r in con.execute("SELECT * FROM mc_schedule").fetchall()]
            for sr in sched_rows:
                start_dt = parse_ist_dt(sr.get("start_at"))
                if not start_dt:
                    continue
                notify_min = int(sr.get("notify_before_min") if sr.get("notify_before_min") is not None else 15)
                if notify_min < 0:
                    continue
                diff_min = (start_dt - cur).total_seconds() / 60.0
                venue = sr.get("venue") or "Main Venue"
                dress = f" · Wear: {sr['dress_code']}" if sr.get("dress_code") else ""
                cat = sr.get("category") or "Conference"
                sid = int(sr["id"])

                # Pre-session reminder (e.g. 15 min before meeting/conference)
                if notify_min > 0 and 0 < diff_min <= notify_min and not sr.get("pre_notified_at"):
                    rem_mins = max(1, int(round(diff_min)))
                    t_pre = f"Upcoming in {rem_mins} min: {sr['title']}"
                    b_pre = f"{cat} at {venue} ({sr['time_range']}){dress}"
                    nid = _insert_sent_notification(con, t_pre, b_pre, cat, "/schedule", sid, cur_str)
                    con.execute("UPDATE mc_schedule SET pre_notified_at = ? WHERE id = ?", (cur_str, sid))
                    dispatched.append((nid, t_pre, b_pre, "/schedule"))

                # Starting right now alert
                if -20 <= diff_min <= 0 and not sr.get("live_notified_at"):
                    t_live = f"Starting Now: {sr['title']}"
                    b_live = f"{cat} is starting at {venue}{dress}"
                    nid = _insert_sent_notification(con, t_live, b_live, cat, "/schedule", sid, cur_str)
                    con.execute("UPDATE mc_schedule SET live_notified_at = ? WHERE id = ?", (cur_str, sid))
                    dispatched.append((nid, t_live, b_live, "/schedule"))

        push_total = 0
        for nid, title, body, link_url in dispatched:
            cnt = dispatch_push_to_all(title, body, url=link_url, tag=f"udaan-{nid}")
            push_total += cnt
            if cnt > 0:
                with db_conn() as con:
                    con.execute("UPDATE mc_notifications SET push_sent_count = ? WHERE id = ?", (cnt, nid))
        return {"notifications_fired": len(dispatched), "pushes_sent": push_total}


def start_notification_scheduler() -> None:
    global _SCHEDULER_STARTED
    if "unittest" in sys.modules or os.environ.get("MEMBER_DISABLE_SCHEDULER") == "1":
        return
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True

    def _loop() -> None:
        while True:
            try:
                run_notification_tick()
            except Exception:
                pass
            time.sleep(20.0)

    t = threading.Thread(target=_loop, name="member-notify-scheduler", daemon=True)
    t.start()


def _ics_escape(txt: str) -> str:
    return (
        (txt or "")
        .replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def build_schedule_ics(row: dict[str, Any], event_title: str = "UDAAN : HIGH FIVE") -> bytes:
    start_dt = parse_ist_dt(row.get("start_at")) or (now_ist().replace(hour=10, minute=0, second=0, microsecond=0))
    end_dt = start_dt + timedelta(hours=2)
    utc_start = start_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    utc_end = end_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    utc_stamp = now_ist().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    uid = f"udaan-highfive-sched-{row.get('id', 0)}@udaanhighfive"

    summary = f"{row.get('title') or 'Conference Session'} ({event_title})"
    location = row.get("venue") or "Jaisalmer Conference Venue"
    desc_parts = [f"Category: {row.get('category') or 'Conference'}"]
    if row.get("dress_code"):
        desc_parts.append(f"Dress Code: {row['dress_code']}")
    if row.get("description"):
        desc_parts.append(str(row["description"]))
    if row.get("map_url"):
        desc_parts.append(f"Location Map: {row['map_url']}")
    description = "\n".join(desc_parts)

    notify_min = max(5, int(row.get("notify_before_min") or 15))
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//UDAAN HIGH FIVE//Conference Itinerary//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{utc_stamp}",
        f"DTSTART:{utc_start}",
        f"DTEND:{utc_end}",
        f"SUMMARY:{_ics_escape(summary)}",
        f"LOCATION:{_ics_escape(location)}",
        f"DESCRIPTION:{_ics_escape(description)}",
        "BEGIN:VALARM",
        f"TRIGGER:-PT{notify_min}M",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_ics_escape(summary)} starts in {notify_min} minutes!",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")
