from __future__ import annotations

import csv
import functools
import io
import json
import os
import secrets
import time
import sys
from datetime import datetime
from typing import Any

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .config import normalize_phone_last10
from .db import db_conn, get_all_cfg, get_cfg, set_cfg
from .notifications import (
    build_schedule_ics,
    dispatch_push_to_all,
    dispatch_push_to_phone,
    enrich_schedule_row,
    format_ist_short,
    get_or_create_vapid_keys,
    iso_ist,
    run_notification_tick,
    schedule_notification,
    send_immediate_notification,
)
from .services import (
    format_food_label,
    format_zone_label,
    get_uploaded_media,
    lookup_hub_registration,
    render_certificate_png,
    render_member_pass_png,
    save_base64_image,
    save_image_upload,
    sync_sponsors_from_hub,
)

bp = Blueprint("member", __name__)

_RATE_LOCK = __import__("threading").Lock()
_FAIL_MAP: dict[str, list[float]] = {}
_LAST_POLL_TICK_AT = 0.0


ADMIN_ACCOUNT_KEY = "__admin__"


def _get_admin_username() -> str:
    return (
        os.environ.get("MEMBER_ADMIN_USER", "").strip().lower()
        or os.environ.get("UDAAN_ADMIN_USER", "").strip().lower()
        or "admin"
    )


def _get_organizer_password() -> str:
    return (
        os.environ.get("MEMBER_ADMIN_PASSWORD", "").strip()
        or os.environ.get("UDAAN_ADMIN_PASSWORD", "").strip()
        or "UdaanEvent@2026"
    )


def _ensure_admin_account() -> None:
    admin_name = os.environ.get("MEMBER_ADMIN_NAME", "").strip() or "Parthiv Patel (Admin)"
    with db_conn() as con:
        con.execute(
            """
            INSERT INTO mc_accounts (
                phone_digits, reg_id, pass_code, full_name, slab_name, zone, food, home_club,
                payment_status, guest_count, partner_name, partner_food, qr_token, password_hash, created_at
            ) VALUES (?, 0, 'UDAAN-ADMIN', ?, 'Admin · All Access', 'All Zones', 'Regular', 'UDAAN : HIGH FIVE Host', 'Paid', 1, NULL, NULL, 'UDAAN-ADMIN-HOST', 'admin-env-managed', ?)
            ON CONFLICT(phone_digits) DO NOTHING
            """,
            (ADMIN_ACCOUNT_KEY, admin_name, datetime.now().isoformat(timespec="seconds")),
        )


def _start_admin_session() -> None:
    _ensure_admin_account()
    session.clear()
    session.permanent = True
    session["member_phone"] = ADMIN_ACCOUNT_KEY
    session["is_organizer"] = True
    session["is_admin"] = True
    session["csrf"] = secrets.token_urlsafe(24)


def _csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return str(session["csrf"])


def _is_json() -> bool:
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in (request.headers.get("Accept") or "")


@bp.before_app_request
def _csrf_protect():
    if request.method == "POST":
        sent = request.form.get("_csrf", "") or request.headers.get("X-CSRF-Token", "")
        if not sent and request.is_json:
            sent = (request.get_json(silent=True) or {}).get("_csrf", "")
        if not sent or sent != session.get("csrf"):
            if _is_json():
                return jsonify({"ok": False, "error": "Session token expired. Please refresh."}), 400
            abort(400, "Security token missing or expired.")


def member_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        phone = session.get("member_phone")
        if not phone:
            return redirect(url_for("member.login", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def organizer_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_organizer"):
            return redirect(url_for("member.manage_login"))
        return fn(*args, **kwargs)

    return wrapper


def _ensure_game_pin(con: Any, phone_digits: str, cur_pin: str | None) -> str:
    if cur_pin and len(str(cur_pin).strip()) == 4 and str(cur_pin).strip().isdigit():
        return str(cur_pin).strip()
    new_pin = f"{secrets.randbelow(9000) + 1000}"
    con.execute("UPDATE mc_accounts SET game_pin = ? WHERE phone_digits = ?", (new_pin, phone_digits))
    return new_pin


def _credit_milestone(con: Any, phone_digits: str, task_key: str, note: str, bonus_pts: int = 0) -> bool:
    has_task = con.execute("SELECT 1 FROM mc_challenges WHERE task_key = ?", (task_key,)).fetchone()
    if not has_task:
        return False
    already = con.execute(
        "SELECT 1 FROM mc_member_progress WHERE phone_digits = ? AND task_key = ?",
        (phone_digits, task_key),
    ).fetchone()
    if already:
        return False
    con.execute(
        "INSERT INTO mc_member_progress(phone_digits, task_key, completed_at, note) VALUES(?, ?, ?, ?) ON CONFLICT(phone_digits, task_key) DO NOTHING",
        (phone_digits, task_key, datetime.now().isoformat(timespec="seconds"), note[:160]),
    )
    if bonus_pts > 0:
        con.execute("UPDATE mc_accounts SET points = COALESCE(points, 0) + ? WHERE phone_digits = ?", (bonus_pts, phone_digits))
    return True


def _current_member() -> dict[str, Any] | None:
    phone = session.get("member_phone")
    if not phone:
        return None
    if phone == ADMIN_ACCOUNT_KEY and not session.get("is_admin"):
        return None
    with db_conn() as con:
        row = con.execute("SELECT * FROM mc_accounts WHERE phone_digits = ?", (phone,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["game_pin"] = _ensure_game_pin(con, phone, d.get("game_pin"))
    d["points"] = int(d.get("points") or 0)
    parts = [p for p in str(d.get("full_name") or "U").split() if p]
    d["initials"] = ((parts[0][0] + parts[1][0]) if len(parts) >= 2 else (parts[0][:2] if parts else "U")).upper()
    d["avatar_url"] = url_for("member.media_file", filename=d["avatar_file"]) if d.get("avatar_file") else ""
    d["is_admin"] = d.get("phone_digits") == ADMIN_ACCOUNT_KEY
    return d


@bp.app_context_processor
def _inject_member_globals():
    m = _current_member()
    alerts_count = 0
    latest_alert_id = 0
    push_subscribed_mine = False
    if m:
        with db_conn() as con:
            row_a = con.execute("SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS mx FROM mc_notifications WHERE status = 'sent'").fetchone()
            alerts_count = int(row_a["n"] or 0)
            latest_alert_id = int(row_a["mx"] or 0)
            push_subscribed_mine = bool(
                con.execute("SELECT 1 FROM mc_push_subscriptions WHERE phone_digits = ? LIMIT 1", (m["phone_digits"],)).fetchone()
            )
    return {
        "csrf": _csrf_token(),
        "cfg": get_all_cfg(),
        "member": m,
        "is_organizer": bool(session.get("is_organizer")),
        "alerts_count": alerts_count,
        "latest_alert_id": latest_alert_id,
        "push_subscribed_mine": push_subscribed_mine,
        "format_ist_short": format_ist_short,
    }


@bp.get("/health")
def health():
    return jsonify({"ok": True, "app": "udaan-highfive-member"})


@bp.get("/manifest.webmanifest")
def manifest():
    data = {
        "name": f"{get_cfg('event_title', 'UDAAN : HIGH FIVE')} — Member App",
        "short_name": "HIGH FIVE",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#fff8f1",
        "theme_color": "#7e1342",
        "icons": [
            {"src": "/static/icons/udaan-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/icons/udaan-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/icons/udaan-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = Response(json.dumps(data), mimetype="application/manifest+json")
    return resp


@bp.get("/service-worker.js")
def service_worker():
    from flask import send_from_directory

    resp = send_from_directory(os.path.join(os.path.dirname(__file__), "..", "static"), "sw.js")
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp


@bp.get("/media/<path:filename>")
def media_file(filename: str):
    item = get_uploaded_media(filename)
    if not item:
        abort(404)
    raw, ctype = item
    return send_file(io.BytesIO(raw), mimetype=ctype)


def _check_rate_limit(key: str) -> bool:
    now = time.monotonic()
    with _RATE_LOCK:
        arr = [t for t in _FAIL_MAP.get(key, []) if now - t < 600.0]
        _FAIL_MAP[key] = arr
        return len(arr) >= 12


def _add_fail(key: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        _FAIL_MAP.setdefault(key, []).append(now)


def _clear_fail(key: str) -> None:
    with _RATE_LOCK:
        _FAIL_MAP.pop(key, None)


def _sync_member_from_reg(acc_phone: str, reg: dict[str, Any]) -> None:
    with db_conn() as con:
        con.execute(
            """
            UPDATE mc_accounts
            SET reg_id = ?, pass_code = ?, full_name = ?, slab_name = ?, zone = ?, food = ?,
                home_club = ?, payment_status = ?, guest_count = ?, partner_name = ?, partner_food = ?, qr_token = ?
            WHERE phone_digits = ?
            """,
            (
                reg.get("reg_id"),
                reg.get("pass_code"),
                reg.get("full_name"),
                reg.get("slab_name"),
                reg.get("zone"),
                reg.get("food"),
                reg.get("home_club"),
                reg.get("payment_status"),
                reg.get("guest_count") or 1,
                reg.get("partner_name") or None,
                reg.get("partner_food") or None,
                reg.get("qr_token") or None,
                acc_phone,
            ),
        )


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("member_phone"):
        return redirect(url_for("member.home"))

    step = "admin" if request.args.get("mode") == "admin" else "phone"
    phone_val = ""
    admin_user_val = _get_admin_username()
    preview_reg: dict[str, Any] | None = None
    existing_name = ""

    if request.method == "POST":
        action = request.form.get("action", "check_phone").strip()

        if action == "admin_login":
            admin_user = request.form.get("admin_user", "").strip().lower() or _get_admin_username()
            admin_pw = request.form.get("password", "")
            rl_key = f"{request.remote_addr}:admin"
            if _check_rate_limit(rl_key):
                flash("Too many Admin login attempts. Please wait 10 minutes.", "error")
                return render_template("login.html", step="admin", admin_user_val=admin_user), 429
            if secrets.compare_digest(admin_user, _get_admin_username()) and secrets.compare_digest(admin_pw, _get_organizer_password()):
                _clear_fail(rl_key)
                _start_admin_session()
                flash("Signed in as Admin (no phone number required). Member App & Organizer Studio unlocked.", "success")
                return redirect(url_for("member.home"))
            _add_fail(rl_key)
            flash("Invalid Admin username or password.", "error")
            return render_template("login.html", step="admin", admin_user_val=admin_user), 401

        raw_phone = request.form.get("phone", "").strip()
        if action == "check_phone" and raw_phone.lower() == _get_admin_username():
            return render_template("login.html", step="admin", admin_user_val=raw_phone.lower())

        phone_digits = normalize_phone_last10(raw_phone)
        phone_val = phone_digits
        rl_key = f"{request.remote_addr}:{phone_digits}"

        if _check_rate_limit(rl_key):
            flash("Too many login attempts. Please wait 10 minutes or contact Parthiv / Registration Desk (+91 91043 14103).", "error")
            return render_template("login.html", step="phone", phone_val=phone_val), 429

        if len(phone_digits) < 7:
            flash("Enter your 10-digit registered mobile number.", "error")
            return render_template("login.html", step="phone", phone_val=raw_phone)

        with db_conn() as con:
            existing = con.execute("SELECT * FROM mc_accounts WHERE phone_digits = ?", (phone_digits,)).fetchone()

        if action == "check_phone":
            if existing:
                step = "password"
                existing_name = existing["full_name"]
            else:
                reg = lookup_hub_registration(phone_digits)
                if not reg:
                    flash(
                        "This mobile number is not registered on UDAAN HUB yet. Please complete registration first or contact Parthiv / Registration Desk (+91 91043 14103).",
                        "error",
                    )
                    step = "phone"
                else:
                    step = "create_password"
                    preview_reg = reg
            return render_template(
                "login.html",
                step=step,
                phone_val=phone_digits,
                preview_reg=preview_reg,
                existing_name=existing_name,
            )

        if action == "create_password":
            pw = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            reg = lookup_hub_registration(phone_digits)
            if not reg:
                flash("Registration check failed for this number on UDAAN HUB.", "error")
                return render_template("login.html", step="phone", phone_val=phone_digits)
            if existing:
                flash("Account already exists for this phone number. Enter your password to sign in.", "info")
                return render_template("login.html", step="password", phone_val=phone_digits, existing_name=existing["full_name"])
            if len(pw) < 4:
                flash("Create a password of at least 4 characters.", "error")
                return render_template("login.html", step="create_password", phone_val=phone_digits, preview_reg=reg)
            if pw != confirm:
                flash("Password and confirm password do not match.", "error")
                return render_template("login.html", step="create_password", phone_val=phone_digits, preview_reg=reg)

            with db_conn() as con:
                con.execute(
                    """
                    INSERT INTO mc_accounts (
                        phone_digits, reg_id, pass_code, full_name, slab_name, zone, food, home_club,
                        payment_status, guest_count, partner_name, partner_food, qr_token, password_hash, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        phone_digits,
                        reg.get("reg_id"),
                        reg.get("pass_code"),
                        reg.get("full_name") or "Delegate",
                        reg.get("slab_name") or "Member",
                        reg.get("zone") or "Unassigned",
                        reg.get("food") or "Regular",
                        reg.get("home_club") or "",
                        reg.get("payment_status") or "Paid",
                        int(reg.get("guest_count") or 1),
                        reg.get("partner_name") or None,
                        reg.get("partner_food") or None,
                        reg.get("qr_token") or None,
                        generate_password_hash(pw),
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )
            _clear_fail(rl_key)
            session.clear()
            session.permanent = True
            session["member_phone"] = phone_digits
            session["csrf"] = secrets.token_urlsafe(24)
            flash(f"Welcome to UDAAN : HIGH FIVE, {reg.get('full_name')}!", "success")
            return redirect(url_for("member.home"))

        if action == "verify_password":
            pw = request.form.get("password", "")
            if not existing or not check_password_hash(existing["password_hash"], pw):
                _add_fail(rl_key)
                flash("Incorrect password. Try again or ask the BoD Organizer Desk to reset it.", "error")
                return render_template(
                    "login.html",
                    step="password",
                    phone_val=phone_digits,
                    existing_name=existing["full_name"] if existing else "",
                )
            latest_reg = lookup_hub_registration(phone_digits)
            if latest_reg:
                _sync_member_from_reg(phone_digits, latest_reg)
            _clear_fail(rl_key)
            session.clear()
            session.permanent = True
            session["member_phone"] = phone_digits
            session["csrf"] = secrets.token_urlsafe(24)
            return redirect(url_for("member.home"))

    return render_template("login.html", step=step, phone_val=phone_val, admin_user_val=admin_user_val)


@bp.get("/logout")
def logout():
    session.pop("member_phone", None)
    session.pop("is_organizer", None)
    session.pop("is_admin", None)
    return redirect(url_for("member.login"))


@bp.get("/")
@member_required
def home():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        all_sched = [enrich_schedule_row(dict(r)) for r in con.execute("SELECT * FROM mc_schedule ORDER BY sort_order, id").fetchall()]
        challenges = con.execute("SELECT COUNT(*) AS n FROM mc_challenges").fetchone()["n"]
        done = con.execute(
            "SELECT COUNT(*) AS n FROM mc_member_progress WHERE phone_digits = ?",
            (m["phone_digits"],),
        ).fetchone()["n"]
        memories_cnt = con.execute("SELECT COUNT(*) AS n FROM mc_memories").fetchone()["n"]
        polls_cnt = con.execute("SELECT COUNT(*) AS n FROM mc_polls WHERE is_active = 1").fetchone()["n"]
        caught_cnt = int(
            con.execute(
                "SELECT COUNT(*) AS n FROM mc_connections WHERE from_phone = ? OR to_phone = ?",
                (m["phone_digits"], m["phone_digits"]),
            ).fetchone()["n"]
            or 0
        )
        photo_rows = [
            dict(r)
            for r in con.execute(
                "SELECT id, author_name, author_zone, caption, photo_file, likes FROM mc_memories WHERE COALESCE(photo_file, '') != '' ORDER BY id DESC LIMIT 4"
            ).fetchall()
        ]
        recent_alerts = [
            dict(r)
            for r in con.execute("SELECT * FROM mc_notifications WHERE status = 'sent' ORDER BY id DESC LIMIT 3").fetchall()
        ]
        upcoming_alerts = [
            dict(r)
            for r in con.execute("SELECT * FROM mc_notifications WHERE status = 'scheduled' ORDER BY scheduled_for ASC, id ASC LIMIT 3").fetchall()
        ]

    for pr in photo_rows:
        pr["photo_url"] = url_for("member.media_file", filename=pr["photo_file"]) if pr.get("photo_file") else ""

    spotlight = next((s for s in all_sched if s["status_tag"] == "now"), None)
    if not spotlight:
        spotlight = next((s for s in all_sched if s["status_tag"] == "soon"), None)
    if not spotlight:
        spotlight = next((s for s in all_sched if s["status_tag"] == "upcoming"), None)
    if not spotlight and all_sched:
        spotlight = all_sched[0]

    return render_template(
        "home.html",
        schedule=all_sched[:4],
        spotlight=spotlight,
        photo_rows=photo_rows,
        caught_cnt=caught_cnt,
        recent_alerts=recent_alerts,
        upcoming_alerts=upcoming_alerts,
        challenge_total=int(challenges or 5),
        challenge_done=int(done or 0),
        memories_cnt=int(memories_cnt or 0),
        polls_cnt=int(polls_cnt or 0),
    )


@bp.get("/pass")
@member_required
def digital_pass():
    m = _current_member()
    assert m is not None
    scanned = request.args.get("code", "").strip()
    if scanned and scanned != (m.get("qr_token") or "") and scanned.upper() != (m.get("pass_code") or "").upper():
        with db_conn() as con:
            other = con.execute(
                "SELECT pass_code FROM mc_accounts WHERE (qr_token = ? OR UPPER(pass_code) = UPPER(?)) AND phone_digits != ? LIMIT 1",
                (scanned, scanned, m["phone_digits"]),
            ).fetchone()
        if other and other["pass_code"]:
            return redirect(url_for("member.challenge", connect=other["pass_code"]))
    return render_template("pass.html")


@bp.get("/pass.png")
@member_required
def digital_pass_png():
    m = _current_member()
    assert m is not None
    buf = render_member_pass_png(m, request.url_root)
    return send_file(buf, mimetype="image/png", as_attachment=False, download_name=f"{m.get('pass_code') or 'UDAAN'}-pass.png")


@bp.get("/certificate")
@member_required
def certificate():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        done = con.execute("SELECT COUNT(*) AS n FROM mc_member_progress WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["n"]
    return render_template("certificate.html", challenge_done=int(done or 0))


@bp.get("/certificate.png")
@member_required
def certificate_png():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        done = con.execute("SELECT COUNT(*) AS n FROM mc_member_progress WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["n"]
    buf = render_certificate_png(m, get_cfg("cert_signoff", "UDAAN : HIGH FIVE Host Committee"), challenge_done=int(done or 0))
    code_sfx = "ADMIN" if m.get("is_admin") else m["phone_digits"][-4:]
    return send_file(buf, mimetype="image/png", as_attachment=False, download_name=f"UDAAN-Certificate-{code_sfx}.png")


@bp.get("/schedule")
@bp.get("/itinerary")
@member_required
def schedule():
    active_cat = request.args.get("cat", "").strip()
    with db_conn() as con:
        raw_rows = [dict(r) for r in con.execute("SELECT * FROM mc_schedule ORDER BY sort_order, id").fetchall()]
    all_cats = []
    for r in raw_rows:
        c = str(r.get("category") or "Conference").strip() or "Conference"
        if c not in all_cats:
            all_cats.append(c)

    days: dict[str, list[dict[str, Any]]] = {}
    for r in raw_rows:
        enr = enrich_schedule_row(r)
        if active_cat and str(enr.get("category") or "Conference").lower() != active_cat.lower():
            continue
        days.setdefault(enr["day_label"], []).append(enr)
    return render_template("schedule.html", days=days, categories=all_cats, active_cat=active_cat)


@bp.get("/schedule/<int:sid>/calendar.ics")
@member_required
def schedule_ics(sid: int):
    with db_conn() as con:
        row = con.execute("SELECT * FROM mc_schedule WHERE id = ?", (sid,)).fetchone()
    if not row:
        abort(404)
    ics_bytes = build_schedule_ics(dict(row), get_cfg("event_title", "UDAAN : HIGH FIVE"))
    return Response(
        ics_bytes,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="udaan-session-{sid}.ics"'},
    )


@bp.get("/alerts")
@member_required
def alerts():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        sent_alerts = [
            dict(r) for r in con.execute("SELECT * FROM mc_notifications WHERE status = 'sent' ORDER BY id DESC LIMIT 40").fetchall()
        ]
        scheduled_alerts = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM mc_notifications WHERE status = 'scheduled' ORDER BY scheduled_for ASC, id ASC"
            ).fetchall()
        ]
        all_sched = [enrich_schedule_row(dict(r)) for r in con.execute("SELECT * FROM mc_schedule ORDER BY sort_order, id").fetchall()]
        itinerary_alerts = [
            s for s in all_sched if s.get("start_at") and int(s.get("notify_before_min") if s.get("notify_before_min") is not None else 15) >= 0 and s.get("status_tag") != "done"
        ]
        my_devices_cnt = int(
            con.execute("SELECT COUNT(*) AS n FROM mc_push_subscriptions WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["n"] or 0
        )
    return render_template(
        "alerts.html",
        sent_alerts=sent_alerts,
        scheduled_alerts=scheduled_alerts,
        itinerary_alerts=itinerary_alerts,
        my_devices_cnt=my_devices_cnt,
    )


@bp.get("/api/push/vapid-public-key")
@member_required
def api_push_vapid_public_key():
    pub_b64, _ = get_or_create_vapid_keys()
    return jsonify({"ok": bool(pub_b64), "publicKey": pub_b64})


@bp.post("/api/push/subscribe")
@member_required
def api_push_subscribe():
    m = _current_member()
    assert m is not None
    body = request.get_json(silent=True) or {}
    sub = body.get("subscription") if isinstance(body.get("subscription"), dict) else body
    endpoint = str(sub.get("endpoint") or "").strip()
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth = str(keys.get("auth") or "").strip()
    device_label = str(body.get("device_label") or request.user_agent.string[:80] or "Phone").strip()[:80]
    if not (endpoint.startswith("https://") and p256dh and auth):
        return jsonify({"ok": False, "error": "Invalid Web Push subscription payload."}), 400
    ts = iso_ist()
    with db_conn() as con:
        con.execute(
            """
            INSERT INTO mc_push_subscriptions(phone_digits, endpoint, p256dh, auth, device_label, created_at, last_seen_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET
                phone_digits = excluded.phone_digits,
                p256dh = excluded.p256dh,
                auth = excluded.auth,
                device_label = excluded.device_label,
                last_seen_at = excluded.last_seen_at
            """,
            (m["phone_digits"], endpoint, p256dh, auth, device_label, ts, ts),
        )
    return jsonify({"ok": True, "message": "Phone alerts enabled for this device!"})


@bp.post("/api/push/unsubscribe")
@member_required
def api_push_unsubscribe():
    m = _current_member()
    assert m is not None
    body = request.get_json(silent=True) or {}
    endpoint = str(body.get("endpoint") or "").strip()
    with db_conn() as con:
        if endpoint:
            con.execute(
                "DELETE FROM mc_push_subscriptions WHERE phone_digits = ? AND endpoint = ?",
                (m["phone_digits"], endpoint),
            )
        else:
            con.execute("DELETE FROM mc_push_subscriptions WHERE phone_digits = ?", (m["phone_digits"],))
    return jsonify({"ok": True})


@bp.post("/api/push/test-self")
@member_required
def api_push_test_self():
    m = _current_member()
    assert m is not None
    sent = dispatch_push_to_phone(
        m["phone_digits"],
        f"{get_cfg('event_title', 'UDAAN : HIGH FIVE')} Alerts Active!",
        "You will now get Conference & Meeting notifications right on your phone.",
        url="/alerts",
    )
    if sent == 0:
        return jsonify({"ok": False, "sent": 0, "error": "No active push subscription found on this device yet. Tap Turn On Phone Alerts first."}), 400
    return jsonify({"ok": True, "sent": sent})


@bp.get("/api/alerts/poll")
@member_required
def api_alerts_poll():
    global _LAST_POLL_TICK_AT
    if "unittest" not in sys.modules:
        now_mono = time.monotonic()
        if now_mono - _LAST_POLL_TICK_AT >= 18.0:
            _LAST_POLL_TICK_AT = now_mono
            try:
                run_notification_tick()
            except Exception:
                pass
    since_id = request.args.get("since_id", type=int) or 0
    with db_conn() as con:
        rows = [
            dict(r)
            for r in con.execute(
                "SELECT id, title, body, category, link_url, sent_at FROM mc_notifications WHERE status = 'sent' AND id > ? ORDER BY id ASC LIMIT 10",
                (since_id,),
            ).fetchall()
        ]
        mx_row = con.execute("SELECT COALESCE(MAX(id), 0) AS mx FROM mc_notifications WHERE status = 'sent'").fetchone()
    return jsonify({"ok": True, "latest_id": int(mx_row["mx"] or 0), "new_alerts": rows})


def _trainer_rank(pts: int) -> tuple[int, str]:
    if pts >= 500:
        return 4, "High-Five Legend"
    if pts >= 250:
        return 3, "Zone Ranger"
    if pts >= 100:
        return 2, "Desert Explorer"
    return 1, "Rookie Catcher"


def _compute_catch_rarity(target: dict[str, Any], my_zone: str, target_zone: str) -> tuple[str, int, bool]:
    z1 = (my_zone or "").strip()
    z2 = (target_zone or "").strip()
    cross_zone = bool(
        z1 and z2 and z1.lower() != z2.lower() and z1 not in ("Unassigned", "All Zones") and z2 not in ("Unassigned", "All Zones")
    )
    slab_low = str(target.get("slab_name") or "").lower()
    if target.get("phone_digits") == ADMIN_ACCOUNT_KEY or "vip" in slab_low or "host" in slab_low or "bod" in slab_low:
        return "Legendary", 100, cross_zone
    if "og" in slab_low or "couple" in slab_low:
        return "Epic", 75, cross_zone
    if cross_zone:
        return "Rare", 50, True
    return "Common", 25, False


def _build_games_snapshot(m: dict[str, Any]) -> dict[str, Any]:
    my_phone = m["phone_digits"]
    with db_conn() as con:
        acc_row = con.execute("SELECT points, game_pin FROM mc_accounts WHERE phone_digits = ?", (my_phone,)).fetchone()
        my_points = int((acc_row["points"] if acc_row else m.get("points")) or 0)
        my_pin = str((acc_row["game_pin"] if acc_row else m.get("game_pin")) or "1000")

        tasks = [dict(r) for r in con.execute("SELECT * FROM mc_challenges ORDER BY sort_order, id").fetchall()]
        prog_rows = con.execute(
            "SELECT task_key, completed_at, note FROM mc_member_progress WHERE phone_digits = ?",
            (my_phone,),
        ).fetchall()

        all_accounts = {
            r["phone_digits"]: dict(r)
            for r in con.execute("SELECT phone_digits, full_name, pass_code, slab_name, zone, home_club, bio, instagram_handle, avatar_file FROM mc_accounts").fetchall()
        }

        zone_wars = [
            {
                "zone": r["zone"] or "Unassigned",
                "total_pts": int(r["total_pts"] or 0),
                "players": int(r["players"] or 0),
            }
            for r in con.execute(
                """
                SELECT COALESCE(zone, 'Unassigned') AS zone, SUM(COALESCE(points, 0)) AS total_pts, COUNT(*) AS players
                FROM mc_accounts
                WHERE phone_digits != ?
                GROUP BY COALESCE(zone, 'Unassigned')
                ORDER BY total_pts DESC, players DESC
                """,
                (ADMIN_ACCOUNT_KEY,),
            ).fetchall()
        ]
        leaderboard = [
            {
                "full_name": r["full_name"],
                "zone": r["zone"] or "Delegate",
                "pass_code": r["pass_code"] or "UDAAN",
                "points": int(r["points"] or 0),
            }
            for r in con.execute(
                """
                SELECT full_name, zone, pass_code, COALESCE(points, 0) AS points
                FROM mc_accounts
                WHERE phone_digits != ?
                ORDER BY points DESC, full_name ASC
                LIMIT 8
                """,
                (ADMIN_ACCOUNT_KEY,),
            ).fetchall()
        ]
        recent_conns = [dict(r) for r in con.execute("SELECT * FROM mc_connections ORDER BY id DESC LIMIT 10").fetchall()]
        my_conns = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM mc_connections WHERE from_phone = ? OR to_phone = ? ORDER BY id DESC",
                (my_phone, my_phone),
            ).fetchall()
        ]
        trivia_rows = [dict(r) for r in con.execute("SELECT * FROM mc_trivia WHERE is_active = 1 ORDER BY id DESC").fetchall()]
        ans_rows = {
            int(r["question_id"]): dict(r)
            for r in con.execute("SELECT * FROM mc_trivia_answers WHERE phone_digits = ?", (my_phone,)).fetchall()
        }

    caught_phones: set[str] = set()
    caught_cards: list[dict[str, Any]] = []
    for mc in my_conns:
        f_phone = mc["to_phone"] if mc["from_phone"] == my_phone else mc["from_phone"]
        caught_phones.add(f_phone)
        f_acc = all_accounts.get(f_phone, {})
        fname = mc["to_name"] if mc["from_phone"] == my_phone else mc["from_name"]
        fzone = mc["to_zone"] if mc["from_phone"] == my_phone else mc["from_zone"]
        pts_p = [p for p in str(fname or "U").split() if p]
        initials = ((pts_p[0][0] + pts_p[1][0]) if len(pts_p) >= 2 else (pts_p[0][:2] if pts_p else "U")).upper()
        caught_cards.append(
            {
                "full_name": fname,
                "zone": fzone or "Delegate",
                "pass_code": f_acc.get("pass_code") or "UDAAN",
                "slab_name": f_acc.get("slab_name") or "Member",
                "home_club": f_acc.get("home_club") or "",
                "instagram_handle": f_acc.get("instagram_handle") or "",
                "avatar_url": url_for("member.media_file", filename=f_acc["avatar_file"]) if f_acc.get("avatar_file") else "",
                "initials": initials,
                "rarity": mc.get("rarity") or ("Rare" if mc.get("is_cross_zone") else "Common"),
                "points_awarded": int(mc.get("points_awarded") or 25),
            }
        )

    # Wild uncaught delegates appearing as silhouettes on Radar
    wild_silhouettes: list[dict[str, Any]] = []
    for ph, acc in all_accounts.items():
        if ph == my_phone or ph in caught_phones:
            continue
        rarity, xp_val, _ = _compute_catch_rarity(acc, m.get("zone") or "", acc.get("zone") or "")
        wild_silhouettes.append(
            {
                "hint_code": acc.get("pass_code") or "UDAAN",
                "zone": acc.get("zone") or "Delegate",
                "slab_name": acc.get("slab_name") or "Member",
                "rarity": rarity,
                "xp_val": xp_val,
            }
        )
    wild_silhouettes = wild_silhouettes[:6]

    done_map = {r["task_key"]: dict(r) for r in prog_rows}
    for t in tasks:
        t["completed"] = t["task_key"] in done_map
        t["completed_at"] = done_map.get(t["task_key"], {}).get("completed_at", "")
        t["note"] = done_map.get(t["task_key"], {}).get("note", "")
    done_cnt = sum(1 for t in tasks if t["completed"])

    trivia_list = []
    for q in trivia_rows:
        qid = int(q["id"])
        opts = json.loads(q["options_json"])
        my_a = ans_rows.get(qid)
        trivia_list.append(
            {
                "id": qid,
                "question": q["question"],
                "options": opts,
                "correct_idx": int(q["correct_idx"]),
                "points": int(q["points"] or 100),
                "answered": my_a is not None,
                "my_choice": int(my_a["option_idx"]) if my_a else -1,
                "is_correct": bool(my_a["is_correct"]) if my_a else False,
                "points_earned": int(my_a["points_earned"]) if my_a else 0,
            }
        )

    lvl, rank_title = _trainer_rank(my_points)
    return {
        "my_points": my_points,
        "my_pin": my_pin,
        "trainer_level": lvl,
        "trainer_rank": rank_title,
        "tasks": tasks,
        "done_cnt": done_cnt,
        "total_cnt": len(tasks),
        "zone_wars": zone_wars,
        "leaderboard": leaderboard,
        "recent_conns": recent_conns,
        "my_conns": my_conns,
        "caught_cards": caught_cards,
        "wild_silhouettes": wild_silhouettes,
        "trivia_list": trivia_list,
    }


@bp.get("/challenge")
@bp.get("/games")
@bp.get("/catch")
@member_required
def challenge():
    m = _current_member()
    assert m is not None
    snap = _build_games_snapshot(m)
    prefill_code = (request.args.get("connect") or request.args.get("target") or "").strip()
    return render_template("challenge.html", prefill_code=prefill_code, **snap)


@bp.get("/api/games/state")
@member_required
def api_games_state():
    m = _current_member()
    assert m is not None
    snap = _build_games_snapshot(m)
    return jsonify(
        {
            "ok": True,
            "my_points": snap["my_points"],
            "trainer_level": snap["trainer_level"],
            "trainer_rank": snap["trainer_rank"],
            "zone_wars": snap["zone_wars"],
            "leaderboard": snap["leaderboard"],
            "recent_conns": snap["recent_conns"][:8],
            "trivia_count": len(snap["trivia_list"]),
        }
    )


@bp.post("/games/connect")
@member_required
def games_connect():
    m = _current_member()
    assert m is not None
    body_json = request.get_json(silent=True) if request.is_json else None
    raw_code = str((body_json or {}).get("partner_code") if body_json else request.form.get("partner_code", "")).strip()
    raw_pin = str((body_json or {}).get("partner_pin") if body_json else request.form.get("partner_pin", "")).strip()

    code_digits = "".join(ch for ch in raw_code if ch.isdigit())
    clean_pin = "".join(ch for ch in raw_pin if ch.isdigit())

    def _err(msg: str, status: int = 400):
        if _is_json():
            return jsonify({"ok": False, "error": msg}), status
        flash(msg, "error")
        return redirect(url_for("member.challenge"))

    if not raw_code or len(clean_pin) != 4:
        return _err("Enter your friend's Pass ID (or phone digits) and their 4-digit Catch PIN.")

    with db_conn() as con:
        candidates = [dict(r) for r in con.execute("SELECT * FROM mc_accounts WHERE phone_digits != ?", (m["phone_digits"],)).fetchall()]
        target = None
        for c in candidates:
            pin_c = str(c.get("game_pin") or "").strip()
            if len(pin_c) != 4 or not secrets.compare_digest(pin_c, clean_pin):
                continue
            c_phone = str(c.get("phone_digits") or "")
            c_pass = str(c.get("pass_code") or "").upper()
            c_reg = str(c.get("reg_id") or "")
            if (
                raw_code.upper() == c_pass
                or (code_digits and (code_digits == c_phone or code_digits == c_reg or c_phone.endswith(code_digits) or c_pass.endswith(code_digits)))
            ):
                target = c
                break

        if not target:
            my_pin = str(m.get("game_pin") or "")
            my_pass = str(m.get("pass_code") or "").upper()
            if clean_pin == my_pin and (raw_code.upper() == my_pass or (code_digits and m["phone_digits"].endswith(code_digits))):
                return _err("You cannot catch yourself — meet another delegate at the event!")
            return _err("Pass ID or 4-digit Catch PIN did not match. Ask your friend to show their UDAAN Catch Card!")

        p1, p2 = sorted([m["phone_digits"], target["phone_digits"]])
        pair_key = f"{p1}:{p2}"
        already = con.execute("SELECT 1 FROM mc_connections WHERE pair_key = ?", (pair_key,)).fetchone()
        if already:
            return _err(f"Already in your Dex! You already caught {target['full_name']}.")

        z1 = (m.get("zone") or "").strip()
        z2 = (target.get("zone") or "").strip()
        rarity, pts, cross_zone = _compute_catch_rarity(target, z1, z2)
        ts = datetime.now().isoformat(timespec="seconds")

        con.execute(
            """
            INSERT INTO mc_connections(pair_key, from_phone, from_name, from_zone, to_phone, to_name, to_zone, is_cross_zone, rarity, points_awarded, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pair_key, m["phone_digits"], m["full_name"], z1, target["phone_digits"], target["full_name"], z2, 1 if cross_zone else 0, rarity, pts, ts),
        )
        con.execute("UPDATE mc_accounts SET points = COALESCE(points, 0) + ? WHERE phone_digits IN (?, ?)", (pts, m["phone_digits"], target["phone_digits"]))

        _credit_milestone(con, m["phone_digits"], "connect_1", f"Caught {target['full_name']}")
        _credit_milestone(con, target["phone_digits"], "connect_1", f"Caught {m['full_name']}")
        if cross_zone:
            _credit_milestone(con, m["phone_digits"], "cross_zone", f"Zone Jumper with {target['full_name']} ({z2})")
            _credit_milestone(con, target["phone_digits"], "cross_zone", f"Zone Jumper with {m['full_name']} ({z1})")

        my_caught_cnt = 0
        for ph_chk in (m["phone_digits"], target["phone_digits"]):
            cnt_c = int(con.execute("SELECT COUNT(*) AS n FROM mc_connections WHERE from_phone = ? OR to_phone = ?", (ph_chk, ph_chk)).fetchone()["n"] or 0)
            if ph_chk == m["phone_digits"]:
                my_caught_cnt = cnt_c
            if cnt_c >= 3:
                _credit_milestone(con, ph_chk, "catch_3", f"Caught {cnt_c} delegates")

        new_pts = int(con.execute("SELECT points FROM mc_accounts WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["points"] or 0)

    t_parts = [p for p in str(target.get("full_name") or "U").split() if p]
    t_init = ((t_parts[0][0] + t_parts[1][0]) if len(t_parts) >= 2 else (t_parts[0][:2] if t_parts else "U")).upper()
    lvl, rank_title = _trainer_rank(new_pts)

    if _is_json():
        return jsonify(
            {
                "ok": True,
                "partner_name": target["full_name"],
                "partner_zone": target.get("zone") or "Delegate",
                "partner_club": target.get("home_club") or "",
                "partner_slab": target.get("slab_name") or "Member",
                "partner_ig": target.get("instagram_handle") or "",
                "partner_bio": target.get("bio") or "",
                "partner_avatar": url_for("member.media_file", filename=target["avatar_file"]) if target.get("avatar_file") else "",
                "partner_initials": t_init,
                "partner_pass": target.get("pass_code") or "UDAAN",
                "rarity": rarity,
                "caught_count": my_caught_cnt,
                "is_cross_zone": cross_zone,
                "points_earned": pts,
                "my_points": new_pts,
                "trainer_level": lvl,
                "trainer_rank": rank_title,
            }
        )
    flash(
        f"GOTCHA! Caught {target['full_name']} [{rarity}] · +{pts} XP!",
        "success",
    )
    return redirect(url_for("member.challenge"))


@bp.post("/games/trivia/<int:qid>/answer")
@member_required
def games_trivia_answer(qid: int):
    m = _current_member()
    assert m is not None
    body_json = request.get_json(silent=True) if request.is_json else None
    raw_idx = body_json.get("option_idx") if body_json and "option_idx" in body_json else request.form.get("option_idx")
    try:
        opt_idx = int(raw_idx) if raw_idx is not None else None
    except (TypeError, ValueError):
        opt_idx = None

    with db_conn() as con:
        q = con.execute("SELECT * FROM mc_trivia WHERE id = ? AND is_active = 1", (qid,)).fetchone()
        if not q:
            abort(404)
        opts = json.loads(q["options_json"])
        if opt_idx is None or opt_idx < 0 or opt_idx >= len(opts):
            abort(400)
        already = con.execute(
            "SELECT * FROM mc_trivia_answers WHERE question_id = ? AND phone_digits = ?",
            (qid, m["phone_digits"]),
        ).fetchone()
        if already:
            if _is_json():
                return jsonify({"ok": False, "error": "You already locked in an answer for this trivia question."}), 409
            flash("You already answered this trivia question!", "info")
            return redirect(url_for("member.challenge"))

        correct_idx = int(q["correct_idx"])
        is_correct = opt_idx == correct_idx
        earned = int(q["points"] or 100) if is_correct else 20
        ts = datetime.now().isoformat(timespec="seconds")
        con.execute(
            """
            INSERT INTO mc_trivia_answers(question_id, phone_digits, option_idx, is_correct, points_earned, answered_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (qid, m["phone_digits"], opt_idx, 1 if is_correct else 0, earned, ts),
        )
        con.execute("UPDATE mc_accounts SET points = COALESCE(points, 0) + ? WHERE phone_digits = ?", (earned, m["phone_digits"]))
        _credit_milestone(con, m["phone_digits"], "trivia_play", f"Answered trivia #{qid}")
        new_pts = int(con.execute("SELECT points FROM mc_accounts WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["points"] or 0)

    if _is_json():
        return jsonify(
            {
                "ok": True,
                "qid": qid,
                "my_choice": opt_idx,
                "correct_idx": correct_idx,
                "is_correct": is_correct,
                "points_earned": earned,
                "my_points": new_pts,
            }
        )
    flash(f"{'Spot on!' if is_correct else 'Nice try!'} +{earned} pts added to your Zone!", "success" if is_correct else "info")
    return redirect(url_for("member.challenge"))


@bp.post("/challenge/toggle")
@member_required
def challenge_toggle():
    m = _current_member()
    assert m is not None
    data = request.get_json(silent=True) if request.is_json else None
    task_key = str((data or {}).get("task_key") if data else request.form.get("task_key", "")).strip()
    note = str((data or {}).get("note") if data else request.form.get("note", "")).strip()[:160]
    with db_conn() as con:
        valid = con.execute("SELECT 1 FROM mc_challenges WHERE task_key = ?", (task_key,)).fetchone()
        if not valid:
            abort(404)
        exists = con.execute(
            "SELECT 1 FROM mc_member_progress WHERE phone_digits = ? AND task_key = ?",
            (m["phone_digits"], task_key),
        ).fetchone()
        ts = datetime.now().isoformat(timespec="seconds")
        if exists:
            con.execute(
                "DELETE FROM mc_member_progress WHERE phone_digits = ? AND task_key = ?",
                (m["phone_digits"], task_key),
            )
            state = "undone"
            completed_at = ""
        else:
            con.execute(
                "INSERT INTO mc_member_progress(phone_digits, task_key, completed_at, note) VALUES(?, ?, ?, ?)",
                (m["phone_digits"], task_key, ts, note),
            )
            state = "done"
            completed_at = ts
        total_cnt = int(con.execute("SELECT COUNT(*) AS n FROM mc_challenges").fetchone()["n"] or 5)
        done_cnt = int(
            con.execute("SELECT COUNT(*) AS n FROM mc_member_progress WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()["n"] or 0
        )
    if _is_json():
        pct = int(round((done_cnt / total_cnt) * 100)) if total_cnt else 0
        return jsonify(
            {
                "ok": True,
                "task_key": task_key,
                "state": state,
                "note": note if state == "done" else "",
                "completed_at": completed_at[:16].replace("T", " "),
                "done_cnt": done_cnt,
                "total_cnt": total_cnt,
                "pct": pct,
            }
        )
    flash("HIGH FIVE Challenge updated!" if state == "done" else "Task unmarked.", "success")
    return redirect(url_for("member.challenge"))


@bp.get("/stage")
@member_required
def stage():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        poll_rows = [dict(r) for r in con.execute("SELECT * FROM mc_polls WHERE is_active = 1 ORDER BY id DESC").fetchall()]
        votes_rows = con.execute("SELECT poll_id, phone_digits, option_idx FROM mc_poll_votes").fetchall()
        qna_rows = [dict(r) for r in con.execute("SELECT * FROM mc_qna ORDER BY is_answered ASC, upvotes DESC, id DESC LIMIT 50").fetchall()]
        qna_voted = {
            r["qna_id"]
            for r in con.execute("SELECT qna_id FROM mc_qna_votes WHERE phone_digits = ?", (m["phone_digits"],)).fetchall()
        }

    polls = []
    for p in poll_rows:
        opts = json.loads(p["options_json"])
        p_votes = [v for v in votes_rows if int(v["poll_id"]) == int(p["id"])]
        total_v = len(p_votes)
        my_choice = next((int(v["option_idx"]) for v in p_votes if v["phone_digits"] == m["phone_digits"]), -1)
        counts = [sum(1 for v in p_votes if int(v["option_idx"]) == idx) for idx in range(len(opts))]
        polls.append(
            {
                "id": p["id"],
                "question": p["question"],
                "total_votes": total_v,
                "my_choice": my_choice,
                "options": [
                    {
                        "idx": idx,
                        "label": lbl,
                        "votes": counts[idx],
                        "pct": round((counts[idx] / total_v) * 100, 1) if total_v else 0,
                    }
                    for idx, lbl in enumerate(opts)
                ],
            }
        )

    for q in qna_rows:
        q["i_upvoted"] = q["id"] in qna_voted

    return render_template("stage.html", polls=polls, qna_rows=qna_rows)


@bp.post("/polls/<int:pid>/vote")
@member_required
def poll_vote(pid: int):
    m = _current_member()
    assert m is not None
    body_json = request.get_json(silent=True) if request.is_json else None
    raw_idx = body_json.get("option_idx") if body_json and "option_idx" in body_json else request.form.get("option_idx")
    try:
        opt_idx = int(raw_idx) if raw_idx is not None else None
    except (TypeError, ValueError):
        opt_idx = None

    with db_conn() as con:
        poll = con.execute("SELECT options_json FROM mc_polls WHERE id = ? AND is_active = 1", (pid,)).fetchone()
        if not poll:
            abort(404)
        opts = json.loads(poll["options_json"])
        if opt_idx is None or opt_idx < 0 or opt_idx >= len(opts):
            abort(400)
        con.execute(
            """
            INSERT INTO mc_poll_votes(poll_id, phone_digits, option_idx, voted_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(poll_id, phone_digits) DO UPDATE SET option_idx = excluded.option_idx, voted_at = excluded.voted_at
            """,
            (pid, m["phone_digits"], opt_idx, datetime.now().isoformat(timespec="seconds")),
        )
        _credit_milestone(con, m["phone_digits"], "stage_vote", f"Voted in stage poll #{pid}", bonus_pts=25)
        p_votes = con.execute("SELECT option_idx FROM mc_poll_votes WHERE poll_id = ?", (pid,)).fetchall()
    if _is_json():
        total_v = len(p_votes)
        counts = [sum(1 for v in p_votes if int(v["option_idx"]) == idx) for idx in range(len(opts))]
        return jsonify(
            {
                "ok": True,
                "poll_id": pid,
                "my_choice": opt_idx,
                "total_votes": total_v,
                "options": [
                    {
                        "idx": idx,
                        "label": lbl,
                        "votes": counts[idx],
                        "pct": round((counts[idx] / total_v) * 100, 1) if total_v else 0,
                    }
                    for idx, lbl in enumerate(opts)
                ],
            }
        )
    flash("Vote recorded!", "success")
    return redirect(url_for("member.stage"))


@bp.post("/qna/ask")
@member_required
def qna_ask():
    m = _current_member()
    assert m is not None
    body_json = request.get_json(silent=True) if request.is_json else None
    question = str((body_json or {}).get("question") if body_json else request.form.get("question", "")).strip()[:240]
    if not question:
        if _is_json():
            return jsonify({"ok": False, "error": "Please type your question or shoutout first."}), 400
        flash("Please type your question or shoutout first.", "error")
        return redirect(url_for("member.stage"))
    ts = datetime.now().isoformat(timespec="seconds")
    with db_conn() as con:
        row = con.execute(
            "INSERT INTO mc_qna(phone_digits, author_name, author_zone, question, upvotes, is_answered, created_at) VALUES(?, ?, ?, ?, 1, 0, ?) RETURNING id",
            (m["phone_digits"], m["full_name"], m.get("zone") or "", question, ts),
        ).fetchone()
        qid = int(row["id"])
        con.execute("INSERT INTO mc_qna_votes(qna_id, phone_digits) VALUES(?, ?) ON CONFLICT(qna_id, phone_digits) DO NOTHING", (qid, m["phone_digits"]))
    if _is_json():
        return jsonify(
            {
                "ok": True,
                "item": {
                    "id": qid,
                    "author_name": m["full_name"],
                    "author_zone": m.get("zone") or "",
                    "question": question,
                    "upvotes": 1,
                    "i_upvoted": True,
                    "is_answered": 0,
                },
            }
        )
    flash("Posted to Stage Q&A!", "success")
    return redirect(url_for("member.stage"))


@bp.post("/qna/<int:qid>/upvote")
@member_required
def qna_upvote(qid: int):
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        exists = con.execute(
            "SELECT 1 FROM mc_qna_votes WHERE qna_id = ? AND phone_digits = ?",
            (qid, m["phone_digits"]),
        ).fetchone()
        if exists:
            con.execute("DELETE FROM mc_qna_votes WHERE qna_id = ? AND phone_digits = ?", (qid, m["phone_digits"]))
            con.execute("UPDATE mc_qna SET upvotes = CASE WHEN upvotes > 0 THEN upvotes - 1 ELSE 0 END WHERE id = ?", (qid,))
            i_upvoted = False
        else:
            con.execute("INSERT INTO mc_qna_votes(qna_id, phone_digits) VALUES(?, ?)", (qid, m["phone_digits"]))
            con.execute("UPDATE mc_qna SET upvotes = upvotes + 1 WHERE id = ?", (qid,))
            i_upvoted = True
        row = con.execute("SELECT upvotes FROM mc_qna WHERE id = ?", (qid,)).fetchone()
    if _is_json():
        return jsonify({"ok": True, "id": qid, "i_upvoted": i_upvoted, "upvotes": int(row["upvotes"] or 0) if row else 0})
    return redirect(url_for("member.stage"))


@bp.route("/memories", methods=["GET", "POST"])
@member_required
def memories():
    m = _current_member()
    assert m is not None
    if request.method == "POST":
        caption = request.form.get("caption", "").strip()[:220]
        photo = request.files.get("photo")
        photo_data = request.form.get("photo_data", "").strip()
        saved_photo = None
        if photo_data:
            try:
                saved_photo = save_base64_image(photo_data, max_dim=1280)
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("member.memories"))
        elif photo and getattr(photo, "filename", ""):
            try:
                saved_photo = save_image_upload(photo, max_dim=1280, square_crop=False)
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("member.memories"))
        if not caption and not saved_photo:
            flash("Add a photo or a short memory note before posting.", "error")
            return redirect(url_for("member.memories"))

        with db_conn() as con:
            con.execute(
                """
                INSERT INTO mc_memories(phone_digits, author_name, author_zone, caption, photo_file, likes, created_at)
                VALUES(?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    m["phone_digits"],
                    m["full_name"],
                    m.get("zone") or "",
                    caption,
                    saved_photo,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            # Automatically credit HIGH FIVE Challenge "memory_wall" task & +25 pts when posting!
            _credit_milestone(con, m["phone_digits"], "memory_wall", "Shared a memory", bonus_pts=25)
        flash("Shared to the UDAAN Memory Wall!", "success")
        return redirect(url_for("member.memories"))

    with db_conn() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM mc_memories ORDER BY id DESC LIMIT 60").fetchall()]
        liked = {
            r["memory_id"]
            for r in con.execute("SELECT memory_id FROM mc_memory_likes WHERE phone_digits = ?", (m["phone_digits"],)).fetchall()
        }
    for r in rows:
        r["i_liked"] = r["id"] in liked
        r["photo_url"] = url_for("member.media_file", filename=r["photo_file"]) if r.get("photo_file") else ""
    return render_template("memories.html", items=rows)


@bp.post("/memories/<int:mid>/like")
@member_required
def memory_like(mid: int):
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        exists = con.execute(
            "SELECT 1 FROM mc_memory_likes WHERE memory_id = ? AND phone_digits = ?",
            (mid, m["phone_digits"]),
        ).fetchone()
        if exists:
            con.execute("DELETE FROM mc_memory_likes WHERE memory_id = ? AND phone_digits = ?", (mid, m["phone_digits"]))
            con.execute("UPDATE mc_memories SET likes = CASE WHEN likes > 0 THEN likes - 1 ELSE 0 END WHERE id = ?", (mid,))
            i_liked = False
        else:
            con.execute("INSERT INTO mc_memory_likes(memory_id, phone_digits) VALUES(?, ?)", (mid, m["phone_digits"]))
            con.execute("UPDATE mc_memories SET likes = likes + 1 WHERE id = ?", (mid,))
            i_liked = True
        row = con.execute("SELECT likes FROM mc_memories WHERE id = ?", (mid,)).fetchone()
    if _is_json():
        return jsonify({"ok": True, "id": mid, "i_liked": i_liked, "likes": int(row["likes"] or 0) if row else 0})
    return redirect(url_for("member.memories"))


@bp.get("/people")
@bp.get("/delegates")
@member_required
def people():
    m = _current_member()
    assert m is not None
    q = request.args.get("q", "").strip().lower()
    active_zone = request.args.get("zone", "").strip()
    with db_conn() as con:
        rows = [
            dict(r)
            for r in con.execute(
                "SELECT phone_digits, pass_code, full_name, slab_name, zone, home_club, bio, instagram_handle, avatar_file, COALESCE(points, 0) AS points FROM mc_accounts ORDER BY COALESCE(points, 0) DESC, full_name ASC"
            ).fetchall()
        ]
        my_conns = con.execute(
            "SELECT from_phone, to_phone FROM mc_connections WHERE from_phone = ? OR to_phone = ?",
            (m["phone_digits"], m["phone_digits"]),
        ).fetchall()

    caught_set = set()
    for c in my_conns:
        caught_set.add(c["to_phone"] if c["from_phone"] == m["phone_digits"] else c["from_phone"])

    zones: list[str] = []
    people_list: list[dict[str, Any]] = []
    for r in rows:
        z = str(r.get("zone") or "Delegate").strip()
        if z and z not in zones and z != "All Zones":
            zones.append(z)
        if active_zone and z.lower() != active_zone.lower():
            continue
        if q:
            hay = f"{r.get('full_name','')} {r.get('home_club','')} {z} {r.get('instagram_handle','')} {r.get('bio','')}".lower()
            if q not in hay:
                continue
        parts = [p for p in str(r.get("full_name") or "U").split() if p]
        initials = ((parts[0][0] + parts[1][0]) if len(parts) >= 2 else (parts[0][:2] if parts else "U")).upper()
        people_list.append(
            {
                "pass_code": r.get("pass_code") or "UDAAN",
                "full_name": r.get("full_name"),
                "slab_name": r.get("slab_name") or "Member",
                "zone": z,
                "home_club": r.get("home_club") or "",
                "bio": r.get("bio") or "",
                "instagram_handle": r.get("instagram_handle") or "",
                "avatar_url": url_for("member.media_file", filename=r["avatar_file"]) if r.get("avatar_file") else "",
                "initials": initials,
                "points": int(r.get("points") or 0),
                "is_me": r["phone_digits"] == m["phone_digits"],
                "is_caught": r["phone_digits"] in caught_set,
            }
        )
    return render_template("people.html", people=people_list, zones=zones, active_zone=active_zone, q=request.args.get("q", ""))


@bp.get("/explore")
@bp.get("/sponsors")
@member_required
def sponsors():
    m = _current_member()
    assert m is not None
    with db_conn() as con:
        custom = [dict(r) for r in con.execute("SELECT * FROM mc_sponsors ORDER BY sort_order, id DESC").fetchall()]
        _credit_milestone(con, m["phone_digits"], "stage_vote", "Explored Jaisalmer & Sponsors")
    for s in custom:
        s["logo_url"] = url_for("member.media_file", filename=s["logo_file"]) if s.get("logo_file") else ""

    hub_sponsors = sync_sponsors_from_hub()
    known_names = {s["name"].strip().lower() for s in custom}
    for hs in hub_sponsors:
        nm = str(hs.get("name") or "").strip()
        if nm and nm.lower() not in known_names:
            custom.append(
                {
                    "id": 0,
                    "name": nm,
                    "tier": hs.get("tier") or "Partner",
                    "tagline": "Official UDAAN : HIGH FIVE Sponsor",
                    "offer_text": "",
                    "website_url": "",
                    "logo_url": "",
                }
            )
    jaisalmer_spots = [
        {"title": "Sonar Quila (Jaisalmer Fort)", "tag": "UNESCO Heritage", "img": "/static/img/fort_sunrise.jpg", "desc": "Golden sandstone living fort famous for sunrise views, rooftop cafes & palace alleys.", "map_url": "https://maps.google.com/?q=Jaisalmer+Fort+Rajasthan"},
        {"title": "Sam Sand Dunes & Folk Arena", "tag": "Desert Safari", "img": "/static/img/dunes_stage.jpg", "desc": "Golden hour camel rides, sunset vistas, desert stage & acoustic nights.", "map_url": "https://maps.google.com/?q=Sam+Sand+Dunes+Jaisalmer"},
        {"title": "Patwon Ki Haveli & Bazaar", "tag": "Heritage & Shopping", "img": "/static/img/bonfire_night.jpg", "desc": "Intricate carved sandstone architecture & authentic Rajasthani handicrafts, bandhani stoles & juttis.", "map_url": "https://maps.google.com/?q=Patwon+Ki+Haveli+Jaisalmer"},
    ]
    return render_template("sponsors.html", sponsors=custom, spots=jaisalmer_spots)


@bp.route("/feedback", methods=["GET", "POST"])
@member_required
def feedback():
    m = _current_member()
    assert m is not None
    if request.method == "POST":
        rating = request.form.get("rating", type=int) or 5
        rating = max(1, min(5, rating))
        fav = request.form.get("favorite_moment", "").strip()[:260]
        sugg = request.form.get("suggestion", "").strip()[:300]
        with db_conn() as con:
            con.execute(
                """
                INSERT INTO mc_feedback(phone_digits, author_name, rating, favorite_moment, suggestion, submitted_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone_digits) DO UPDATE SET
                    author_name = excluded.author_name,
                    rating = excluded.rating,
                    favorite_moment = excluded.favorite_moment,
                    suggestion = excluded.suggestion,
                    submitted_at = excluded.submitted_at
                """,
                (m["phone_digits"], m["full_name"], rating, fav, sugg, datetime.now().isoformat(timespec="seconds")),
            )
        flash("Thank you for rating UDAAN : HIGH FIVE! Your feedback helps us make every event better.", "success")
        return redirect(url_for("member.feedback"))

    with db_conn() as con:
        my_fb = con.execute("SELECT * FROM mc_feedback WHERE phone_digits = ?", (m["phone_digits"],)).fetchone()
    return render_template("feedback.html", my_fb=dict(my_fb) if my_fb else None)


@bp.route("/profile", methods=["GET", "POST"])
@member_required
def profile():
    m = _current_member()
    assert m is not None
    if request.method == "POST":
        kind = request.form.get("kind", "bio")
        if kind == "password":
            if m.get("is_admin"):
                flash("Admin password is controlled by MEMBER_ADMIN_PASSWORD in Render Environment settings.", "info")
                return redirect(url_for("member.profile"))
            old_pw = request.form.get("old", "")
            new_pw = request.form.get("new", "")
            if not check_password_hash(m["password_hash"], old_pw):
                flash("Current password is incorrect.", "error")
            elif len(new_pw) < 4:
                flash("New password must be at least 4 characters.", "error")
            else:
                with db_conn() as con:
                    con.execute("UPDATE mc_accounts SET password_hash = ? WHERE phone_digits = ?", (generate_password_hash(new_pw), m["phone_digits"]))
                flash("Your Member App password has been updated.", "success")
            return redirect(url_for("member.profile"))

        bio = request.form.get("bio", "").strip()[:200]
        ig = request.form.get("instagram_handle", "").strip().lstrip("@").split("?")[0].strip("/")[:40]
        av_file = m.get("avatar_file")
        up = request.files.get("avatar")
        if up and getattr(up, "filename", ""):
            try:
                av_file = save_image_upload(up, max_dim=400, square_crop=True)
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("member.profile"))
        with db_conn() as con:
            con.execute(
                "UPDATE mc_accounts SET bio = ?, instagram_handle = ?, avatar_file = ? WHERE phone_digits = ?",
                (bio or None, ig or None, av_file, m["phone_digits"]),
            )
        flash("Delegate profile saved!", "success")
        return redirect(url_for("member.profile"))

    return render_template("profile.html")


# ---------- Organizer Studio (/manage — Host / Event Content Controls) ----------


@bp.route("/manage/login", methods=["GET", "POST"])
def manage_login():
    if session.get("is_organizer") and session.get("member_phone"):
        return redirect(url_for("member.manage"))
    if request.method == "POST":
        rl_key = f"{request.remote_addr}:manage"
        if _check_rate_limit(rl_key):
            flash("Too many login attempts. Please wait 10 minutes.", "error")
            return render_template("manage_login.html"), 429
        pw = request.form.get("password", "")
        if secrets.compare_digest(pw, _get_organizer_password()):
            _clear_fail(rl_key)
            _start_admin_session()
            flash("Admin access & Organizer Event Studio unlocked (no phone number needed).", "success")
            return redirect(url_for("member.manage"))
        _add_fail(rl_key)
        flash("Incorrect Admin / Organizer password.", "error")
    return render_template("manage_login.html")


@bp.get("/manage/logout")
def manage_logout():
    session.pop("is_organizer", None)
    session.pop("is_admin", None)
    if session.get("member_phone") == ADMIN_ACCOUNT_KEY:
        session.pop("member_phone", None)
    return redirect(url_for("member.login") if not session.get("member_phone") else url_for("member.home"))


@bp.route("/manage", methods=["GET", "POST"])
@organizer_required
def manage():
    if request.method == "POST":
        kind = request.form.get("kind", "")
        if kind == "config":
            for k in ("event_title", "event_subtitle", "event_dates", "photo_vault_url", "aftermovie_url", "helpline_name", "helpline_phone", "jaisalmer_tips", "cert_signoff"):
                set_cfg(k, request.form.get(k, "").strip())
            flash("Event Guide settings saved!", "success")
        elif kind == "schedule_add":
            notify_before = request.form.get("notify_before_min", type=int)
            if notify_before is None:
                notify_before = 15
            with db_conn() as con:
                con.execute(
                    """
                    INSERT INTO mc_schedule(day_label, time_range, title, venue, dress_code, description, map_url, category, start_at, notify_before_min, sort_order)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request.form.get("day_label", "Day 1").strip(),
                        request.form.get("time_range", "").strip(),
                        request.form.get("title", "").strip(),
                        request.form.get("venue", "").strip(),
                        request.form.get("dress_code", "").strip(),
                        request.form.get("description", "").strip(),
                        request.form.get("map_url", "").strip(),
                        request.form.get("category", "Conference").strip() or "Conference",
                        request.form.get("start_at", "").strip()[:16],
                        notify_before,
                        request.form.get("sort_order", type=int) or 10,
                    ),
                )
            flash("Itinerary session added (with auto alert settings saved)!", "success")
        elif kind == "notify_send":
            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            cat = request.form.get("category", "Conference").strip() or "Conference"
            link_url = request.form.get("link_url", "/alerts").strip() or "/alerts"
            when = request.form.get("when", "now").strip()
            sched_for = request.form.get("scheduled_for", "").strip()
            if not title or not body:
                flash("Enter both a notification title and message.", "error")
            elif when == "schedule":
                if not sched_for:
                    flash("Pick a date & time for the scheduled phone notification.", "error")
                else:
                    schedule_notification(title, body, sched_for, category=cat, link_url=link_url)
                    flash(f"Scheduled phone notification for {format_ist_short(sched_for)}!", "success")
            else:
                _, pushed = send_immediate_notification(title, body, category=cat, link_url=link_url)
                flash(f"Notification sent! Reached {pushed} subscribed phone(s) + posted in Alerts.", "success")
        elif kind == "notify_delete":
            nid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("DELETE FROM mc_notifications WHERE id = ?", (nid,))
            flash("Notification entry removed.", "success")
        elif kind == "notify_tick_now":
            res = run_notification_tick()
            flash(f"Checked scheduled alerts: fired {res['notifications_fired']}, pushed to {res['pushes_sent']} device(s).", "success")
        elif kind == "notify_test_all":
            pushed = dispatch_push_to_all(
                f"Test Alert · {get_cfg('event_title', 'UDAAN : HIGH FIVE')}",
                "Conference notifications are working smoothly on your phone!",
                url="/alerts",
                tag="udaan-admin-test",
            )
            flash(f"Sent test lock-screen push to {pushed} subscribed device(s).", "success")
        elif kind == "schedule_delete":
            sid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("DELETE FROM mc_schedule WHERE id = ?", (sid,))
            flash("Schedule session removed.", "success")
        elif kind == "sponsor_add":
            logo_file = None
            up = request.files.get("logo")
            if up and getattr(up, "filename", ""):
                try:
                    logo_file = save_image_upload(up, max_dim=500, square_crop=False)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("member.manage"))
            with db_conn() as con:
                con.execute(
                    "INSERT INTO mc_sponsors(name, tier, tagline, offer_text, website_url, logo_file, sort_order) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        request.form.get("name", "").strip(),
                        request.form.get("tier", "Partner").strip(),
                        request.form.get("tagline", "").strip(),
                        request.form.get("offer_text", "").strip(),
                        request.form.get("website_url", "").strip(),
                        logo_file,
                        1,
                    ),
                )
            flash("Sponsor card added!", "success")
        elif kind == "sponsor_delete":
            sid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("DELETE FROM mc_sponsors WHERE id = ?", (sid,))
            flash("Sponsor removed.", "success")
        elif kind == "poll_add":
            q = request.form.get("question", "").strip()
            opts = [o.strip() for o in request.form.get("options", "").splitlines() if o.strip()]
            if q and len(opts) >= 2:
                with db_conn() as con:
                    con.execute(
                        "INSERT INTO mc_polls(question, options_json, is_active, created_at) VALUES(?, ?, 1, ?)",
                        (q, json.dumps(opts), datetime.now().isoformat(timespec="seconds")),
                    )
                flash("Live Stage Poll published!", "success")
            else:
                flash("Enter a poll question and at least 2 options (one per line).", "error")
        elif kind == "poll_delete":
            pid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("DELETE FROM mc_poll_votes WHERE poll_id = ?", (pid,))
                con.execute("DELETE FROM mc_polls WHERE id = ?", (pid,))
            flash("Poll removed.", "success")
        elif kind == "trivia_add":
            q = request.form.get("question", "").strip()
            opts = [o.strip() for o in request.form.get("options", "").splitlines() if o.strip()]
            corr = request.form.get("correct_idx", type=int) or 0
            pts = max(10, request.form.get("points", type=int) or 100)
            if not q or len(opts) < 2:
                flash("Enter a trivia question and at least 2 options.", "error")
            else:
                corr = max(0, min(corr, len(opts) - 1))
                with db_conn() as con:
                    con.execute(
                        "INSERT INTO mc_trivia(question, options_json, correct_idx, points, is_active, created_at) VALUES(?, ?, ?, ?, 1, ?)",
                        (q, json.dumps(opts), corr, pts, datetime.now().isoformat(timespec="seconds")),
                    )
                if request.form.get("notify_all") == "1":
                    send_immediate_notification(
                        f"Live Trivia Round (+{pts} pts)!",
                        q[:160],
                        category="Conference",
                        link_url="/games",
                    )
                flash("Live Trivia question published!", "success")
        elif kind == "trivia_delete":
            tid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("DELETE FROM mc_trivia_answers WHERE question_id = ?", (tid,))
                con.execute("DELETE FROM mc_trivia WHERE id = ?", (tid,))
            flash("Trivia question removed.", "success")
        elif kind == "qna_mark":
            qid = request.form.get("id", type=int)
            with db_conn() as con:
                con.execute("UPDATE mc_qna SET is_answered = 1 WHERE id = ?", (qid,))
            flash("Marked Q&A question answered.", "success")
        elif kind == "member_reset_pw":
            ph = normalize_phone_last10(request.form.get("phone", ""))
            with db_conn() as con:
                con.execute("DELETE FROM mc_accounts WHERE phone_digits = ?", (ph,))
            flash(f"Reset login for {ph}. They can now create a fresh password on next login.", "success")
        elif kind == "roster_csv":
            txt = request.form.get("roster_csv", "").strip()
            cnt = 0
            if txt:
                reader = csv.DictReader(io.StringIO(txt))
                with db_conn() as con:
                    for row in reader:
                        ph = normalize_phone_last10(row.get("Phone") or row.get("phone") or "")
                        nm = (row.get("Name") or row.get("name") or "").strip()
                        if len(ph) >= 7 and nm:
                            con.execute(
                                """
                                INSERT INTO mc_roster_fallback(phone_digits, reg_id, pass_code, full_name, slab_name, zone, food, home_club, payment_status, guest_count, partner_name, partner_food)
                                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(phone_digits) DO UPDATE SET
                                    full_name = excluded.full_name, slab_name = excluded.slab_name, zone = excluded.zone, food = excluded.food
                                """,
                                (
                                    ph,
                                    0,
                                    (row.get("ID") or f"UDAAN-{ph[-4:]}").strip(),
                                    nm,
                                    (row.get("Slab") or "Member").strip(),
                                    format_zone_label(row.get("Zone")),
                                    format_food_label(row.get("Food")),
                                    (row.get("Home Club") or "").strip(),
                                    (row.get("Payment Status") or "Paid").strip(),
                                    int(row.get("Guests") or 1),
                                    (row.get("Partner Name") or "").strip(),
                                    format_food_label(row.get("Partner Food")) if row.get("Partner Food") else "",
                                ),
                            )
                            cnt += 1
            flash(f"Loaded {cnt} verified member phone(s) into fallback roster.", "success")
        return redirect(url_for("member.manage"))

    with db_conn() as con:
        schedule_rows = [dict(r) for r in con.execute("SELECT * FROM mc_schedule ORDER BY sort_order, id").fetchall()]
        sponsor_rows = [dict(r) for r in con.execute("SELECT * FROM mc_sponsors ORDER BY sort_order, id DESC").fetchall()]
        poll_rows = [dict(r) for r in con.execute("SELECT * FROM mc_polls ORDER BY id DESC").fetchall()]
        trivia_rows = [dict(r) for r in con.execute("SELECT * FROM mc_trivia ORDER BY id DESC").fetchall()]
        qna_rows = [dict(r) for r in con.execute("SELECT * FROM mc_qna ORDER BY is_answered ASC, upvotes DESC").fetchall()]
        fb_rows = [dict(r) for r in con.execute("SELECT * FROM mc_feedback ORDER BY submitted_at DESC").fetchall()]
        conns_cnt = int(con.execute("SELECT COUNT(*) AS n FROM mc_connections").fetchone()["n"] or 0)
        accounts_cnt = con.execute("SELECT COUNT(*) AS n FROM mc_accounts WHERE phone_digits != ?", (ADMIN_ACCOUNT_KEY,)).fetchone()["n"]
        push_subs_cnt = int(con.execute("SELECT COUNT(*) AS n FROM mc_push_subscriptions").fetchone()["n"] or 0)
        notif_rows = [dict(r) for r in con.execute("SELECT * FROM mc_notifications ORDER BY CASE WHEN status = 'scheduled' THEN 0 ELSE 1 END, id DESC LIMIT 40").fetchall()]
        finishers = [
            dict(r)
            for r in con.execute(
                """
                SELECT a.full_name, a.phone_digits, a.zone, a.slab_name, COUNT(p.task_key) AS done_cnt
                FROM mc_accounts a
                JOIN mc_member_progress p ON p.phone_digits = a.phone_digits
                WHERE a.phone_digits != ?
                GROUP BY a.phone_digits, a.full_name, a.zone, a.slab_name
                HAVING COUNT(p.task_key) >= 5
                """,
                (ADMIN_ACCOUNT_KEY,),
            ).fetchall()
        ]
    return render_template(
        "manage.html",
        schedule_rows=schedule_rows,
        sponsor_rows=sponsor_rows,
        poll_rows=poll_rows,
        trivia_rows=trivia_rows,
        conns_cnt=conns_cnt,
        qna_rows=qna_rows,
        fb_rows=fb_rows,
        notif_rows=notif_rows,
        push_subs_cnt=push_subs_cnt,
        accounts_cnt=accounts_cnt,
        finishers=finishers,
    )
