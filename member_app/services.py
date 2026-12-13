from __future__ import annotations

import io
import mimetypes
import os
import re
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import qrcode
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps
from werkzeug.utils import secure_filename

from .config import ALLOWED_IMAGE_EXTS, MAX_UPLOAD_BYTES, UPLOAD_DIR, normalize_phone_last10
from .db import db_conn, get_database_url, is_postgres


def _pick_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def format_zone_label(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return "Unassigned"
    if val.isdigit():
        return f"Zone {val}"
    m = re.fullmatch(r"zone\s*[-:]?\s*(\d+)", val, re.I)
    return f"Zone {m.group(1)}" if m else val


def format_food_label(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return "Regular"
    low = val.lower()
    if "jain" in low:
        return "Jain"
    if "reg" in low or "veg" in low or "norm" in low:
        return "Regular"
    return val


def save_image_bytes(raw_bytes: bytes, max_dim: int = 1280, square_crop: bool = False) -> str | None:
    if not raw_bytes:
        return None
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("Image is too large (max 10 MB).")

    try:
        im = Image.open(io.BytesIO(raw_bytes))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            rgba = im.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        else:
            im = im.convert("RGB")
        if square_crop:
            w, h = im.size
            side = max(1, min(w, h))
            im = im.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
            im = im.resize((max_dim, max_dim), Image.Resampling.LANCZOS)
        else:
            im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        out = io.BytesIO()
        im.save(out, format="JPEG", quality=86, optimize=True)
        img_bytes = out.getvalue()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Invalid or corrupted image file.") from exc

    fname = secure_filename(f"{uuid.uuid4().hex}.jpg")
    (UPLOAD_DIR / fname).write_bytes(img_bytes)
    with db_conn() as con:
        con.execute(
            """
            INSERT INTO mc_uploads(filename, content_type, data, created_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(filename) DO UPDATE SET content_type = excluded.content_type, data = excluded.data
            """,
            (fname, "image/jpeg", img_bytes, datetime.now().isoformat(timespec="seconds")),
        )
    return fname


def save_image_upload(file: Any, max_dim: int = 1280, square_crop: bool = False) -> str | None:
    if not file or not getattr(file, "filename", ""):
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("Please upload a PNG, JPG, JPEG, or WEBP image.")
    return save_image_bytes(file.read(), max_dim=max_dim, square_crop=square_crop)


def save_base64_image(data_url: str, max_dim: int = 1280) -> str | None:
    import base64

    txt = (data_url or "").strip()
    if not txt or "," not in txt or not txt.startswith("data:image/"):
        return None
    b64_part = txt.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64_part, validate=True)
    except Exception as exc:
        raise ValueError("Invalid framed selfie image data.") from exc
    return save_image_bytes(raw, max_dim=max_dim, square_crop=False)


def get_uploaded_media(filename: str) -> tuple[bytes, str] | None:
    safe = secure_filename(filename)
    if not safe or safe != filename:
        return None
    disk = UPLOAD_DIR / safe
    if disk.is_file():
        return disk.read_bytes(), mimetypes.guess_type(safe)[0] or "image/jpeg"
    with db_conn() as con:
        row = con.execute("SELECT data, content_type FROM mc_uploads WHERE filename = ?", (safe,)).fetchone()
    if row:
        return bytes(row["data"]), str(row["content_type"] or "image/jpeg")
    return None


def lookup_hub_registration(phone: str) -> dict[str, Any] | None:
    """Verify phone against UDAAN HUB via Bridge API, shared Postgres/SQLite registrations table, or fallback roster."""
    target = normalize_phone_last10(phone)
    if len(target) < 7:
        return None

    # 1. Local fallback roster synced/imported into Member App (always fast if present)
    with db_conn() as con:
        fb_rows = con.execute("SELECT * FROM mc_roster_fallback").fetchall()
        for r in fb_rows:
            if normalize_phone_last10(r["phone_digits"]) == target:
                return dict(r)

        # 2. Direct shared Hub `registrations` table (e.g. when sharing Render Postgres DATABASE_URL)
        try:
            if is_postgres():
                has_tbl = con.execute("SELECT to_regclass('public.registrations') AS t").fetchone()
                has_reg = bool(has_tbl and has_tbl["t"])
            else:
                has_tbl = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='registrations'").fetchone()
                has_reg = bool(has_tbl)
            if has_reg:
                reg_rows = con.execute(
                    """
                    SELECT r.id, r.name, r.phone, r.payment_status, r.zone, r.food, r.home_club,
                           r.guest_count, r.partner_name, r.partner_food, r.qr_token, s.name AS slab_name
                    FROM registrations r
                    JOIN slabs s ON s.id = r.slab_id
                    WHERE r.payment_status != 'Rejected'
                    ORDER BY CASE r.payment_status WHEN 'Paid' THEN 0 ELSE 1 END, r.id DESC
                    """
                ).fetchall()
                for rr in reg_rows:
                    if normalize_phone_last10(rr["phone"] or "") == target:
                        return {
                            "reg_id": int(rr["id"]),
                            "pass_code": f"UDAAN-{int(rr['id']):04d}",
                            "full_name": rr["name"],
                            "phone_digits": target,
                            "slab_name": rr["slab_name"],
                            "zone": format_zone_label(rr["zone"]),
                            "food": format_food_label(rr["food"]),
                            "home_club": rr["home_club"] or "",
                            "payment_status": rr["payment_status"],
                            "guest_count": int(rr["guest_count"] or 1),
                            "partner_name": rr["partner_name"] or "",
                            "partner_food": format_food_label(rr["partner_food"]) if rr["partner_food"] else "",
                            "qr_token": rr["qr_token"],
                        }
        except Exception:
            pass

    # 3. Local Hub SQLite file path override (`HUB_DB_PATH` env var on desktop/dev)
    hub_db = os.environ.get("HUB_DB_PATH", "").strip()
    if hub_db and Path(hub_db).is_file():
        try:
            hcon = sqlite3.connect(hub_db, timeout=5.0)
            hcon.row_factory = sqlite3.Row
            try:
                reg_rows = hcon.execute(
                    """
                    SELECT r.id, r.name, r.phone, r.payment_status, r.zone, r.food, r.home_club,
                           r.guest_count, r.partner_name, r.partner_food, r.qr_token, s.name AS slab_name
                    FROM registrations r
                    JOIN slabs s ON s.id = r.slab_id
                    WHERE r.payment_status != 'Rejected'
                    ORDER BY CASE r.payment_status WHEN 'Paid' THEN 0 ELSE 1 END, r.id DESC
                    """
                ).fetchall()
                for rr in reg_rows:
                    if normalize_phone_last10(rr["phone"] or "") == target:
                        return {
                            "reg_id": int(rr["id"]),
                            "pass_code": f"UDAAN-{int(rr['id']):04d}",
                            "full_name": rr["name"],
                            "phone_digits": target,
                            "slab_name": rr["slab_name"],
                            "zone": format_zone_label(rr["zone"]),
                            "food": format_food_label(rr["food"]),
                            "home_club": rr["home_club"] or "",
                            "payment_status": rr["payment_status"],
                            "guest_count": int(rr["guest_count"] or 1),
                            "partner_name": rr["partner_name"] or "",
                            "partner_food": format_food_label(rr["partner_food"]) if rr["partner_food"] else "",
                            "qr_token": rr["qr_token"],
                        }
            finally:
                hcon.close()
        except Exception:
            pass

    # 4. Separate Render / Cloud UDAAN HUB HTTP Bridge (`HUB_API_URL` + `HUB_BRIDGE_TOKEN`)
    hub_url = os.environ.get("HUB_API_URL", "").strip().rstrip("/")
    bridge_tok = os.environ.get("HUB_BRIDGE_TOKEN", "").strip()
    if hub_url and bridge_tok:
        try:
            resp = requests.get(
                f"{hub_url}/api/bridge/member-lookup",
                params={"phone": target},
                headers={"X-Bridge-Token": bridge_tok, "Accept": "application/json"},
                timeout=6,
            )
            if resp.ok:
                payload = resp.json()
                if payload.get("found") and payload.get("member"):
                    m = payload["member"]
                    return {
                        "reg_id": int(m.get("reg_id") or 0),
                        "pass_code": str(m.get("pass_code") or f"UDAAN-{int(m.get('reg_id') or 0):04d}"),
                        "full_name": str(m.get("name") or "Delegate"),
                        "phone_digits": target,
                        "slab_name": str(m.get("slab_name") or "Member"),
                        "zone": str(m.get("zone") or "Unassigned"),
                        "food": str(m.get("food") or "Regular"),
                        "home_club": str(m.get("home_club") or ""),
                        "payment_status": str(m.get("payment_status") or "Pending"),
                        "guest_count": int(m.get("guest_count") or 1),
                        "partner_name": str(m.get("partner_name") or ""),
                        "partner_food": str(m.get("partner_food") or ""),
                        "qr_token": str(m.get("qr_token") or ""),
                    }
        except Exception:
            pass
    return None


def sync_sponsors_from_hub() -> list[dict[str, Any]]:
    """Fetch public sponsor list from shared Hub DB or Bridge API if mc_sponsors is empty."""
    rows: list[dict[str, Any]] = []
    with db_conn() as con:
        try:
            if is_postgres():
                has_tbl = con.execute("SELECT to_regclass('public.sponsorships') AS t").fetchone()
                ok_tbl = bool(has_tbl and has_tbl["t"])
            else:
                has_tbl = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sponsorships'").fetchone()
                ok_tbl = bool(has_tbl)
            if ok_tbl:
                for r in con.execute("SELECT sponsor_name, tier FROM sponsorships ORDER BY id DESC").fetchall():
                    rows.append({"name": r["sponsor_name"], "tier": r["tier"]})
                return rows
        except Exception:
            pass

    hub_url = os.environ.get("HUB_API_URL", "").strip().rstrip("/")
    bridge_tok = os.environ.get("HUB_BRIDGE_TOKEN", "").strip()
    if hub_url and bridge_tok:
        try:
            resp = requests.get(
                f"{hub_url}/api/bridge/sponsors",
                headers={"X-Bridge-Token": bridge_tok, "Accept": "application/json"},
                timeout=5,
            )
            if resp.ok:
                return resp.json().get("sponsors") or []
        except Exception:
            pass
    return rows


def render_member_pass_png(acc: dict[str, Any], app_url: str) -> io.BytesIO:
    w, h = 760, 440
    img = Image.new("RGB", (w, h), "#0f172a")
    draw = ImageDraw.Draw(img)

    draw.rectangle([(0, 0), (w, 128)], fill="#7e1342")
    draw.rectangle([(0, 122), (w, 128)], fill="#f59e0b")

    f_h1 = _pick_font(28, bold=True)
    f_sub = _pick_font(16, bold=False)
    f_name = _pick_font(30, bold=True)
    f_lbl = _pick_font(15, bold=False)
    f_val = _pick_font(20, bold=True)

    draw.text((34, 26), "UDAAN : HIGH FIVE", fill="#ffffff", font=f_h1)
    draw.text((34, 66), "Jaisalmer Golden City · Official Delegate Pass", fill="#fde68a", font=f_sub)
    pass_code = acc.get("pass_code") or f"UDAAN-{int(acc.get('reg_id') or 0):04d}"
    pw = int(draw.textlength(pass_code, font=f_val))
    draw.text((w - pw - 34, 44), pass_code, fill="#ffffff", font=f_val)

    draw.text((34, 152), str(acc.get("full_name") or "Delegate")[:34], fill="#ffffff", font=f_name)
    if acc.get("partner_name"):
        draw.text((34, 192), f"Couple Partner: {acc['partner_name'][:32]}", fill="#fde68a", font=f_sub)

    y_meta = 236
    draw.text((34, y_meta), "SLAB", fill="#94a3b8", font=f_lbl)
    draw.text((34, y_meta + 22), str(acc.get("slab_name") or "Member"), fill="#f8fafc", font=f_val)

    draw.text((220, y_meta), "ZONE", fill="#94a3b8", font=f_lbl)
    draw.text((220, y_meta + 22), str(acc.get("zone") or "Unassigned"), fill="#f8fafc", font=f_val)

    draw.text((34, 314), "FOOD", fill="#94a3b8", font=f_lbl)
    food_str = str(acc.get("food") or "Regular")
    if acc.get("partner_food"):
        food_str += f" + {acc['partner_food']}"
    draw.text((34, 336), food_str[:28], fill="#34d399" if "jain" in food_str.lower() else "#f8fafc", font=f_val)

    status = str(acc.get("payment_status") or "Paid")
    st_color = "#10b981" if status == "Paid" else "#f59e0b"
    draw.rounded_rectangle([(34, 382), (186, 414)], radius=8, fill=st_color)
    draw.text((52, 389), status.upper(), fill="#0f172a", font=f_sub)

    qr_target = acc.get("qr_token") or pass_code
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(f"{app_url.rstrip('/')}/pass?code={qr_target}")
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#0f172a", back_color="#ffffff").convert("RGB").resize((210, 210))
    draw.rounded_rectangle([(502, 166), (728, 392)], radius=14, fill="#ffffff")
    img.paste(qr_img, (510, 174))

    out = io.BytesIO()
    img.save(out, format="PNG")
    out.seek(0)
    return out


def render_certificate_png(acc: dict[str, Any], signoff: str, challenge_done: int = 0) -> io.BytesIO:
    w, h = 1100, 780
    img = Image.new("RGB", (w, h), "#fffdf9")
    draw = ImageDraw.Draw(img)

    # Royal Gold & Crimson Frame
    draw.rectangle([(24, 24), (w - 24, h - 24)], outline="#d97706", width=5)
    draw.rectangle([(40, 40), (w - 40, h - 40)], outline="#7e1342", width=2)
    draw.rectangle([(40, 40), (w - 40, 178)], fill="#7e1342")
    draw.rectangle([(40, 172), (w - 40, 178)], fill="#f59e0b")

    f_head = _pick_font(36, bold=True)
    f_sub = _pick_font(20, bold=False)
    f_title = _pick_font(32, bold=True)
    f_name = _pick_font(48, bold=True)
    f_body = _pick_font(22, bold=False)
    f_meta = _pick_font(18, bold=True)

    head_txt = "UDAAN : HIGH FIVE"
    draw.text(((w - int(draw.textlength(head_txt, font=f_head))) // 2, 74), head_txt, fill="#ffffff", font=f_head)
    sub_txt = "JAISALMER GOLDEN CITY CONFERENCE · CERTIFICATE OF PARTICIPATION"
    draw.text(((w - int(draw.textlength(sub_txt, font=f_sub))) // 2, 126), sub_txt, fill="#fde68a", font=f_sub)

    cert_lbl = "THIS PROUDLY CERTIFIES THAT"
    draw.text(((w - int(draw.textlength(cert_lbl, font=f_meta))) // 2, 242), cert_lbl, fill="#9a3412", font=f_meta)

    g_name = str(acc.get("full_name") or "Delegate").strip()
    draw.text(((w - int(draw.textlength(g_name, font=f_name))) // 2, 294), g_name, fill="#0f172a", font=f_name)
    draw.line([(210, 368), (w - 210, 368)], fill="#d97706", width=3)

    club_txt = f"{acc.get('home_club')} · {acc.get('zone') or ''}".strip(" ·")
    if club_txt:
        draw.text(((w - int(draw.textlength(club_txt, font=f_body))) // 2, 386), club_txt, fill="#475569", font=f_body)

    msg1 = "attended and brought unforgettable fellowship to UDAAN : HIGH FIVE in Jaisalmer."
    draw.text(((w - int(draw.textlength(msg1, font=f_body))) // 2, 444), msg1, fill="#334155", font=f_body)

    badge_line = f"Pass ID: {acc.get('pass_code') or 'UDAAN'}   ·   Slab: {acc.get('slab_name') or 'Delegate'}"
    if challenge_done >= 5:
        badge_line += "   ·   HIGH FIVE 5/5 FINISHER"
    draw.text(((w - int(draw.textlength(badge_line, font=f_meta))) // 2, 510), badge_line, fill="#7e1342", font=f_meta)

    draw.line([(320, 646), (w - 320, 646)], fill="#cbd5e1", width=2)
    draw.text(((w - int(draw.textlength(signoff, font=f_meta))) // 2, 662), signoff, fill="#334155", font=f_meta)

    out = io.BytesIO()
    img.save(out, format="PNG")
    out.seek(0)
    return out
