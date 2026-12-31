"""Renderer PNG de inalta rezolutie pentru dashboard-ul dinamic SpotPilot (Pillow).

Genereaza un poster portrait (1080px latime) cu estetica dark obsidian + violet glow:
- Header cu logo SpotPilot + interval de date
- Hero title + accent + KPI card cu minute ascultate
- Grid dinamic: card lista principala (Top N albume / artisti / piese / playlisturi) +
  card Donut Chart anti-aliased (4x supersampling) pentru top genuri
- Spotlight card ("Cea mai ascultata piesa") cu coperta, buton "Asculta din nou" si
  waveform equalizer luminos
- Footer cu atribuire Spotify Web API
"""

from __future__ import annotations

import io
import math
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

USER_AGENT = "Spotpilot/0.1.0 (https://github.com/FiredMosquito831/Spotpilot)"

THEME_RGB = {
    "violet": {
        "accent": (139, 92, 246),
        "accent_bright": (167, 139, 250),
        "accent_deep": (109, 40, 217),
        "glow": (105, 50, 220),
        "glow2": (37, 99, 235),
    },
    "emerald": {
        "accent": (16, 185, 129),
        "accent_bright": (52, 211, 153),
        "accent_deep": (4, 120, 87),
        "glow": (16, 160, 115),
        "glow2": (14, 116, 144),
    },
    "crimson": {
        "accent": (239, 68, 68),
        "accent_bright": (248, 113, 113),
        "accent_deep": (185, 28, 28),
        "glow": (210, 45, 65),
        "glow2": (126, 34, 206),
    },
    "amber": {
        "accent": (245, 158, 11),
        "accent_bright": (251, 191, 36),
        "accent_deep": (180, 83, 9),
        "glow": (220, 135, 20),
        "glow2": (180, 50, 60),
    },
}

_FONT_CACHE: dict[tuple[bool, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (bold, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    if os.name == "nt":
        win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        candidates = (
            [win_fonts / "segoeuib.ttf", win_fonts / "arialbd.ttf"]
            if bold
            else [win_fonts / "segoeui.ttf", win_fonts / "arial.ttf"]
        )
    else:
        candidates = (
            [
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
                Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
                Path("/System/Library/Fonts/Helvetica.ttc"),
            ]
            if bold
            else [
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
                Path("/System/Library/Fonts/Helvetica.ttc"),
            ]
        )

    for path in candidates:
        if path.is_file():
            try:
                font = ImageFont.truetype(str(path), size=size)
                _FONT_CACHE[key] = font
                return font
            except OSError:
                continue

    fallback = ImageFont.load_default()
    _FONT_CACHE[key] = fallback
    return fallback


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    if len(h) == 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            pass
    return (139, 92, 246)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    clean = " ".join((text or "").split())
    if not clean or max_width <= 12:
        return ""
    if draw.textlength(clean, font=font) <= max_width:
        return clean
    ell = "…"
    lo, hi = 0, len(clean)
    best = ell
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = clean[:mid].rstrip() + ell
        if draw.textlength(cand, font=font) <= max_width:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    w, h = size
    scale = 4
    mask = Image.new("L", (w * scale, h * scale), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, w * scale - 1, h * scale - 1], radius=radius * scale, fill=255)
    return mask.resize((w, h), Image.Resampling.LANCZOS)


def _fetch_cover_image(url: str | None, timeout: float = 8.0) -> Image.Image | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=timeout)
        if resp.status_code >= 400:
            return None
        img = Image.open(io.BytesIO(resp.content))
        return ImageOps.exif_transpose(img).convert("RGB")
    except Exception:
        return None


def _prefetch_covers(urls: list[str | None]) -> dict[str, Image.Image]:
    unique = list({u for u in urls if u and u.startswith(("http://", "https://"))})
    if not unique:
        return {}
    out: dict[str, Image.Image] = {}
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as pool:
        futs = {u: pool.submit(_fetch_cover_image, u) for u in unique}
        for u, fut in futs.items():
            img = fut.result()
            if img is not None:
                out[u] = img
    return out


def _paste_cover(
    canvas: Image.Image,
    src_img: Image.Image | None,
    xy: tuple[int, int],
    size: int,
    radius: int,
    accent: tuple[int, int, int],
    label_hint: str = "♪",
) -> None:
    if src_img is not None:
        tile = ImageOps.fit(src_img, (size, size), method=Image.Resampling.LANCZOS).convert("RGBA")
    else:
        tile = Image.new("RGBA", (size, size), (28, 25, 48, 255))
        td = ImageDraw.Draw(tile)
        fnt = _load_font(max(18, size // 3), bold=True)
        ch = (label_hint.strip()[:1] or "♪").upper()
        bbox = td.textbbox((0, 0), ch, font=fnt)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        td.text(((size - tw) / 2, (size - th) / 2 - bbox[1]), ch, font=fnt, fill=accent)
    mask = _rounded_mask((size, size), radius)
    canvas.paste(tile, xy, mask)


def _draw_waveform_bars(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    w: int,
    h: int,
    color: tuple[int, int, int, int] | tuple[int, int, int],
    ratios: tuple[float, ...] = (0.36, 0.78, 0.56, 1.0, 0.44),
) -> None:
    n = len(ratios)
    bar_w = max(3, int(w / (n * 1.75)))
    gap = (w - n * bar_w) / max(1, n - 1) if n > 1 else 0
    for i, r in enumerate(ratios):
        bh = max(bar_w, int(h * r))
        bx = int(x + i * (bar_w + gap))
        by = int(y + (h - bh) / 2)
        draw.rounded_rectangle([bx, by, bx + bar_w, by + bh], radius=bar_w // 2, fill=color)


def _draw_card(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    *,
    radius: int = 24,
    fill: tuple[int, int, int, int] = (18, 16, 34, 218),
    outline: tuple[int, int, int, int] = (255, 255, 255, 26),
) -> None:
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=2)
    canvas.alpha_composite(overlay)


def _draw_icon_badge(
    canvas: Image.Image,
    xy: tuple[int, int],
    size: int,
    accent: tuple[int, int, int],
    kind: str,
) -> None:
    x, y = xy
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([x, y, x + size, y + size], radius=10, fill=(*accent, 52), outline=(*accent, 90), width=1)
    cx, cy = x + size // 2, y + size // 2
    col = (*accent, 255)
    if kind == "disc":
        r = size // 3 - 1
        od.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=3)
        od.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=col)
    elif kind == "bars":
        _draw_waveform_bars(od, x + 9, y + 10, size - 18, size - 20, col, (0.45, 1.0, 0.7))
    elif kind == "note":
        od.rectangle([cx + 1, cy - 9, cx + 4, cy + 6], fill=col)
        od.rectangle([cx + 1, cy - 9, cx + 10, cy - 6], fill=col)
        od.ellipse([cx - 7, cy + 2, cx + 4, cy + 10], fill=col)
    else:
        _draw_waveform_bars(od, x + 8, y + 9, size - 16, size - 18, col, (0.4, 0.85, 0.6, 1.0))
    canvas.alpha_composite(overlay)


def _make_background(width: int, height: int, theme: dict[str, tuple[int, int, int]]) -> Image.Image:
    # Construim glow-urile pe rezolutie mica pentru gradiente ultra-line
    sw, sh = 270, max(300, int(height / 4))
    bg = Image.new("RGBA", (sw, sh), (7, 6, 15, 255))
    glow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)

    g1 = theme["glow"]
    g2 = theme["glow2"]
    gd.ellipse([int(sw * 0.30), int(-sh * 0.08), int(sw * 1.25), int(sh * 0.44)], fill=(*g1, 95))
    gd.ellipse([int(-sw * 0.30), int(sh * 0.56), int(sw * 0.62), int(sh * 1.06)], fill=(*g2, 58))
    gd.ellipse([int(sw * 0.45), int(sh * 0.70), int(sw * 1.20), int(sh * 1.12)], fill=(*g1, 68))

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=42))
    bg.alpha_composite(glow_layer)
    return bg.resize((width, height), Image.Resampling.BICUBIC)


def _render_donut(
    genres: list[dict[str, Any]],
    size: int,
    accent: tuple[int, int, int],
    *,
    chart_style: str = "donut",
) -> Image.Image:
    scale = 4
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = int(S * 0.03)
    outer_box = [pad, pad, S - pad, S - pad]
    r_outer = (S - 2 * pad) / 2.0
    is_pie = chart_style == "pie"
    r_inner = 0.0 if is_pie else r_outer * 0.33
    cx = cy = S / 2.0

    start_deg = -90.0
    label_specs: list[tuple[float, float, str]] = []
    for g in genres:
        pct = max(1, int(g.get("percent") or 0))
        sweep = (pct / 100.0) * 360.0
        end_deg = start_deg + sweep
        rgb = _hex_to_rgb(str(g.get("color") or "#7c3aed"))
        draw.pieslice(
            outer_box,
            start=start_deg,
            end=end_deg,
            fill=(*rgb, 255),
            outline=(16, 14, 28, 255) if is_pie and len(genres) > 1 else None,
            width=3 * scale if is_pie and len(genres) > 1 else 0,
        )
        if pct >= 6:
            mid = math.radians(start_deg + sweep / 2.0)
            lr = r_outer * 0.62 if is_pie else (r_outer + r_inner) * 0.53
            label_specs.append((cx + lr * math.cos(mid), cy + lr * math.sin(mid), f"{pct}%"))
        start_deg = end_deg

    if not is_pie:
        # Decupaj central curat + logo SpotPilot
        hole_box = [cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner]
        draw.ellipse(hole_box, fill=(14, 12, 26, 255))
        logo_r = int(r_inner * 0.90)
        draw.ellipse([cx - logo_r, cy - logo_r, cx + logo_r, cy + logo_r], fill=(20, 17, 38, 255))
        _draw_waveform_bars(
            draw,
            int(cx - r_inner * 0.48),
            int(cy - r_inner * 0.42),
            int(r_inner * 0.96),
            int(r_inner * 0.84),
            (*accent, 255),
            (0.42, 0.86, 0.60, 1.0, 0.48),
        )

    fnt_pct = _load_font(int(23 * scale), bold=True)
    for lx, ly, txt in label_specs:
        bbox = draw.textbbox((0, 0), txt, font=fnt_pct)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((lx - tw / 2, ly - th / 2 - bbox[1]), txt, font=fnt_pct, fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _draw_daily_minutes_card(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    daily: list[dict[str, Any]],
    accent: tuple[int, int, int],
    accent_bright: tuple[int, int, int],
    accent_deep: tuple[int, int, int],
    note: str = "",
) -> None:
    x1, y1, x2, y2 = box
    card_w = x2 - x1
    card_h = y2 - y1
    _draw_card(canvas, box, radius=24)
    _draw_icon_badge(canvas, (x1 + 24, y1 + 22), 40, accent, "bars")
    draw = ImageDraw.Draw(canvas)
    f_card_title = _load_font(23, bold=True)
    f_note = _load_font(16, bold=False)
    draw.text((x1 + 78, y1 + 26), "Minute ascultate zilnic", font=f_card_title, fill=(255, 255, 255, 255))
    if note:
        nw = draw.textlength(note, font=f_note)
        draw.text((x2 - 28 - nw, y1 + 32), note, font=f_note, fill=(165, 174, 194, 220))

    if not daily:
        f_empty = _load_font(18, bold=False)
        draw.text((x1 + 32, y1 + card_h // 2), "Nu există redări înregistrate pentru acest interval.", font=f_empty, fill=(160, 168, 185, 220))
        return

    chart_left = x1 + 68
    chart_right = x2 - 36
    chart_top = y1 + 104
    chart_bot = y2 - 68
    chart_w = chart_right - chart_left
    chart_h = chart_bot - chart_top

    max_val = max((float(d.get("minutes") or 0) for d in daily), default=0.0)
    scale_max = max(30.0, math.ceil(max_val / 20.0) * 20.0)

    # Linii de grila orizontale + etichete axa Y
    f_axis = _load_font(14, bold=False)
    for frac in (0.0, 0.5, 1.0):
        gy = int(chart_bot - frac * chart_h)
        y_val = int(round(scale_max * frac))
        draw.line([(chart_left, gy), (chart_right, gy)], fill=(255, 255, 255, 28 if frac == 0 else 18), width=2 if frac == 0 else 1)
        ylbl = f"{y_val}m"
        yw = draw.textlength(ylbl, font=f_axis)
        draw.text((chart_left - 12 - yw, gy - 9), ylbl, font=f_axis, fill=(148, 158, 178, 210))

    n = len(daily)
    slot_w = chart_w / float(n)
    bar_w = min(64, max(24, int(slot_w * 0.54)))
    peak_min = max((float(d.get("minutes") or 0) for d in daily), default=0.0)

    f_val = _load_font(17, bold=True)
    f_day = _load_font(17, bold=True)
    f_num = _load_font(15, bold=False)

    glow_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    bars_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(bars_layer)

    for idx, d in enumerate(daily):
        mins = float(d.get("minutes") or 0)
        cx = chart_left + (idx + 0.5) * slot_w
        bx1 = int(cx - bar_w / 2)
        bx2 = int(cx + bar_w / 2)
        is_peak = peak_min > 0 and abs(mins - peak_min) < 0.01

        if mins > 0:
            bh = max(10, int((mins / scale_max) * chart_h))
            by1 = chart_bot - bh
            if is_peak:
                gd.rounded_rectangle([bx1 - 4, by1 - 4, bx2 + 4, chart_bot], radius=12, fill=(*accent, 115))
                bd.rounded_rectangle([bx1, by1, bx2, chart_bot], radius=10, fill=(*accent_bright, 255))
            else:
                bd.rounded_rectangle([bx1, by1, bx2, chart_bot], radius=10, fill=(*accent, 235))
            # Accent subtil luminos pe varful barei
            bd.rounded_rectangle([bx1, by1, bx2, min(chart_bot, by1 + 10)], radius=6, fill=(*accent_bright, 210))
            val_txt = f"{round(mins)}m"
            vw = draw.textlength(val_txt, font=f_val)
            draw.text((cx - vw / 2, by1 - 26), val_txt, font=f_val, fill=(255, 255, 255, 255) if is_peak else (210, 216, 230, 235))
        else:
            bd.rounded_rectangle([bx1, chart_bot - 5, bx2, chart_bot], radius=3, fill=(255, 255, 255, 34))
            val_txt = "0m"
            vw = draw.textlength(val_txt, font=f_val)
            draw.text((cx - vw / 2, chart_bot - 30), val_txt, font=f_val, fill=(130, 140, 162, 180))

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=12))
    canvas.alpha_composite(glow_layer)
    canvas.alpha_composite(bars_layer)

    draw = ImageDraw.Draw(canvas)
    for idx, d in enumerate(daily):
        cx = chart_left + (idx + 0.5) * slot_w
        day_txt = str(d.get("day_short") or "")
        num_txt = str(d.get("day_num") or "")
        mins = float(d.get("minutes") or 0)
        is_peak = peak_min > 0 and abs(mins - peak_min) < 0.01
        dw = draw.textlength(day_txt, font=f_day)
        nw = draw.textlength(num_txt, font=f_num)
        draw.text((cx - dw / 2, chart_bot + 12), day_txt, font=f_day, fill=(*accent_bright, 255) if is_peak else (220, 226, 238, 240))
        draw.text((cx - nw / 2, chart_bot + 36), num_txt, font=f_num, fill=(155, 165, 185, 215))


def _load_real_spotify_logo(target_height: int = 38) -> Image.Image | None:
    logo_path = Path(__file__).resolve().parent / "data" / "spotify_logo_full.png"
    if not logo_path.is_file():
        return None
    try:
        img = Image.open(logo_path).convert("RGBA")
        w, h = img.size
        if h <= 0:
            return None
        new_w = max(1, int(round(w * (target_height / float(h)))))
        return img.resize((new_w, target_height), Image.Resampling.LANCZOS)
    except Exception:
        return None


def _draw_spotlight_waveform(
    canvas: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    accent: tuple[int, int, int],
    accent_bright: tuple[int, int, int],
) -> None:
    heights = [0.10, 0.16, 0.24, 0.18, 0.34, 0.48, 0.36, 0.62, 0.84, 0.56, 0.96, 0.72, 0.92, 0.64, 0.78, 0.46, 0.58, 0.32, 0.40, 0.24, 0.16, 0.12]
    n = len(heights)
    bar_w = max(4, int(w / (n * 1.9)))
    gap = (w - n * bar_w) / max(1, n - 1)
    cy = y + h // 2

    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for i, r in enumerate(heights):
        bh = max(8, int(h * r))
        bx = int(x + i * (bar_w + gap))
        gd.rounded_rectangle([bx - 1, cy - bh // 2, bx + bar_w + 1, cy + bh // 2], radius=bar_w, fill=(*accent, 140))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=9))
    canvas.alpha_composite(glow)

    fg = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    for i, r in enumerate(heights):
        bh = max(6, int(h * r))
        bx = int(x + i * (bar_w + gap))
        alpha = int(110 + 145 * r)
        col = accent_bright if r > 0.7 else accent
        fd.rounded_rectangle([bx, cy - bh // 2, bx + bar_w, cy + bh // 2], radius=bar_w // 2, fill=(*col, alpha))
    canvas.alpha_composite(fg)


def render_dashboard_png(data: dict[str, Any], out_path: Path) -> Path:
    """Randeaza datele dashboard-ului intr-un fisier PNG de inalta rezolutie."""
    theme = THEME_RGB.get(str(data.get("theme") or "violet"), THEME_RGB["violet"])
    accent = theme["accent"]
    accent_bright = theme["accent_bright"]
    accent_deep = theme["accent_deep"]

    prim = data["primary_section"]
    prim_items = list(prim.get("items") or [])
    genres = list(data.get("genres") or [])
    show_genres = len(genres) > 0
    chart_style = str(data.get("chart_style") or "donut")
    show_daily_chart = bool(data.get("show_daily_chart"))
    daily_minutes = list(data.get("daily_minutes") or [])
    show_user_footer = bool(data.get("show_user_footer", True))
    spotlight = data.get("spotlight")

    # Pre-descarcam toate copertele in paralel
    cover_urls = [it.get("cover_url") for it in prim_items]
    if spotlight:
        cover_urls.append(spotlight.get("cover_url"))
    covers = _prefetch_covers(cover_urls)

    W = 1080
    pad_x = 52
    inner_w = W - 2 * pad_x

    row_h = 108
    list_header_h = 84
    list_body_h = max(1, len(prim_items)) * row_h + 26
    genres_body_h = 370 + len(genres) * 44 + 28 if show_genres else 0
    main_card_h = max(list_header_h + list_body_h, list_header_h + genres_body_h if show_genres else 0)

    topbar_y = 48
    hero_y = 148
    main_y = 358
    cur_bottom = main_y + main_card_h

    daily_h = 356 if show_daily_chart else 0
    daily_y = cur_bottom + (28 if show_daily_chart else 0)
    if show_daily_chart:
        cur_bottom = daily_y + daily_h

    sp_h = 278 if spotlight else 0
    sp_y = cur_bottom + (28 if spotlight else 0)
    if spotlight:
        cur_bottom = sp_y + sp_h

    footer_y = cur_bottom + 40
    H = footer_y + 84

    canvas = _make_background(W, H, theme)
    draw = ImageDraw.Draw(canvas)

    # ---------- TOPBAR ----------
    _draw_waveform_bars(draw, pad_x, topbar_y + 4, 42, 38, (*accent, 255), (0.42, 0.90, 0.62, 1.0, 0.48))
    f_brand = _load_font(40, bold=True)
    draw.text((pad_x + 56, topbar_y - 4), "SpotPilot", font=f_brand, fill=(255, 255, 255, 255))

    f_date_main = _load_font(23, bold=True)
    f_date_sub = _load_font(17, bold=False)
    date_lbl = str(data.get("date_range_label") or "").upper()
    period_lbl = str(data.get("period_label") or "").upper()
    dm_w = draw.textlength(date_lbl, font=f_date_main)
    ds_w = draw.textlength(period_lbl, font=f_date_sub)
    draw.text((W - pad_x - dm_w, topbar_y + 2), date_lbl, font=f_date_main, fill=(*accent_bright, 255))
    draw.text((W - pad_x - ds_w, topbar_y + 32), period_lbl, font=f_date_sub, fill=(180, 185, 200, 220))

    # ---------- HERO + KPI ----------
    f_hero = _load_font(60, bold=True)
    f_hero_sub = _load_font(22, bold=False)
    kpi_w, kpi_h = 410, 152
    kpi_x = W - pad_x - kpi_w
    kpi_y = hero_y + 8
    hero_max_w = kpi_x - pad_x - 24

    title_txt = _fit_text(draw, str(data.get("title") or "Muzica ta."), f_hero, hero_max_w)
    acc_txt = _fit_text(draw, str(data.get("accent_title") or "Sunetul tău."), f_hero, hero_max_w)
    sub_txt = _fit_text(draw, str(data.get("subtitle") or ""), f_hero_sub, hero_max_w)

    draw.text((pad_x, hero_y), title_txt, font=f_hero, fill=(255, 255, 255, 255))
    draw.text((pad_x, hero_y + 68), acc_txt, font=f_hero, fill=(*accent_bright, 255))
    draw.text((pad_x, hero_y + 144), sub_txt, font=f_hero_sub, fill=(188, 194, 210, 230))

    _draw_card(canvas, (kpi_x, kpi_y, kpi_x + kpi_w, kpi_y + kpi_h), radius=24, fill=(22, 18, 44, 222))
    draw = ImageDraw.Draw(canvas)

    # Circle waveform badge inside KPI card
    badge_r = 46
    bcx, bcy = kpi_x + 70, kpi_y + kpi_h // 2
    glow_kpi = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gkd = ImageDraw.Draw(glow_kpi)
    gkd.ellipse([bcx - badge_r - 6, bcy - badge_r - 6, bcx + badge_r + 6, bcy + badge_r + 6], fill=(*accent, 110))
    glow_kpi = glow_kpi.filter(ImageFilter.GaussianBlur(radius=14))
    canvas.alpha_composite(glow_kpi)
    draw = ImageDraw.Draw(canvas)
    draw.ellipse([bcx - badge_r, bcy - badge_r, bcx + badge_r, bcy + badge_r], fill=(*accent_deep, 255), outline=(*accent_bright, 190), width=2)
    _draw_waveform_bars(draw, bcx - 24, bcy - 22, 48, 44, (255, 255, 255, 255), (0.42, 0.88, 0.60, 1.0, 0.48))

    kpi = data["kpi"]
    f_kpi_lbl = _load_font(17, bold=False)
    f_kpi_val = _load_font(52, bold=True)
    f_kpi_note = _load_font(15, bold=False)
    kx = kpi_x + 138
    kmax = kpi_w - 156
    mins_str = f"{int(kpi.get('total_minutes') or 0):,}".replace(",", ".")
    draw.text((kx, kpi_y + 20), _fit_text(draw, str(kpi.get("label") or "Total minute ascultate"), f_kpi_lbl, kmax), font=f_kpi_lbl, fill=(205, 210, 224, 230))
    draw.text((kx, kpi_y + 44), mins_str, font=f_kpi_val, fill=(255, 255, 255, 255))
    if kpi.get("delta_pct") is not None:
        sign = "+" if kpi["delta_pct"] >= 0 else ""
        delta_txt = f"{sign}{kpi['delta_pct']}% față de săptămâna trecută"
        d_col = (*accent_bright, 255)
    else:
        delta_txt = str(kpi.get("note") or "")
        d_col = (165, 173, 192, 220)
    draw.text((kx, kpi_y + 112), _fit_text(draw, delta_txt, f_kpi_note, kmax), font=f_kpi_note, fill=d_col)

    # ---------- MAIN 2-COLUMN GRID ----------
    gap = 24
    if show_genres:
        left_w = int((inner_w - gap) * 0.54)
        right_w = inner_w - gap - left_w
    else:
        left_w = inner_w
        right_w = 0

    left_box = (pad_x, main_y, pad_x + left_w, main_y + main_card_h)
    _draw_card(canvas, left_box, radius=24)
    _draw_icon_badge(canvas, (pad_x + 24, main_y + 22), 40, accent, "disc")
    draw = ImageDraw.Draw(canvas)
    f_card_title = _load_font(23, bold=True)
    draw.text((pad_x + 78, main_y + 26), _fit_text(draw, str(prim.get("title") or "Top"), f_card_title, left_w - 100), font=f_card_title, fill=(255, 255, 255, 255))

    f_rank = _load_font(28, bold=True)
    f_item_t = _load_font(21, bold=True)
    f_item_s = _load_font(17, bold=False)
    f_item_m = _load_font(15, bold=True)

    cur_y = main_y + list_header_h
    if not prim_items:
        draw.text((pad_x + 28, cur_y + 30), "Niciun element găsit pentru filtrele alese.", font=f_item_s, fill=(160, 168, 185, 220))
    for item in prim_items:
        rank_txt = str(item.get("rank") or "")
        draw.text((pad_x + 26, cur_y + 24), rank_txt, font=f_rank, fill=(*accent_bright, 255))
        _paste_cover(
            canvas,
            covers.get(item.get("cover_url") or ""),
            (pad_x + 68, cur_y + 4),
            84,
            12,
            accent,
            str(item.get("title") or "♪"),
        )
        draw = ImageDraw.Draw(canvas)
        tx = pad_x + 170
        tmax = left_w - 196
        draw.text((tx, cur_y + 12), _fit_text(draw, str(item.get("title") or ""), f_item_t, tmax), font=f_item_t, fill=(255, 255, 255, 255))
        draw.text((tx, cur_y + 42), _fit_text(draw, str(item.get("subtitle") or ""), f_item_s, tmax), font=f_item_s, fill=(176, 184, 200, 230))
        meta = str(item.get("meta") or "").strip()
        if meta:
            draw.text((tx, cur_y + 66), _fit_text(draw, meta, f_item_m, tmax), font=f_item_m, fill=(*accent_bright, 225))
        cur_y += row_h

    # Right card: Donut chart
    if show_genres:
        rx = pad_x + left_w + gap
        right_box = (rx, main_y, rx + right_w, main_y + main_card_h)
        _draw_card(canvas, right_box, radius=24)
        _draw_icon_badge(canvas, (rx + 24, main_y + 22), 40, accent, "bars")
        draw = ImageDraw.Draw(canvas)
        draw.text((rx + 78, main_y + 26), _fit_text(draw, "Top genuri ascultate", f_card_title, right_w - 100), font=f_card_title, fill=(255, 255, 255, 255))

        donut_size = min(330, right_w - 72)
        donut_img = _render_donut(genres, donut_size, accent, chart_style=chart_style)
        dx = rx + (right_w - donut_size) // 2
        dy = main_y + 92
        canvas.alpha_composite(donut_img, (dx, dy))

        draw = ImageDraw.Draw(canvas)
        f_leg = _load_font(21, bold=False)
        f_leg_pct = _load_font(20, bold=True)
        ly = dy + donut_size + 32
        lx = rx + 58
        for g in genres:
            col = _hex_to_rgb(str(g.get("color") or "#7c3aed"))
            draw.ellipse([lx, ly + 6, lx + 18, ly + 24], fill=(*col, 255))
            name = _fit_text(draw, str(g.get("name") or ""), f_leg, right_w - 165)
            draw.text((lx + 32, ly), name, font=f_leg, fill=(238, 242, 248, 245))
            pct_txt = f"{int(g.get('percent') or 0)}%"
            pw = draw.textlength(pct_txt, font=f_leg_pct)
            draw.text((rx + right_w - 50 - pw, ly + 1), pct_txt, font=f_leg_pct, fill=(175, 184, 202, 230))
            ly += 44

    # ---------- DAILY MINUTES BAR CHART ----------
    if show_daily_chart:
        _draw_daily_minutes_card(
            canvas,
            (pad_x, daily_y, W - pad_x, daily_y + daily_h),
            daily_minutes,
            accent,
            accent_bright,
            accent_deep,
            note=str(kpi.get("note") or ""),
        )

    # ---------- SPOTLIGHT CARD ----------
    if spotlight:
        sp_box = (pad_x, sp_y, W - pad_x, sp_y + sp_h)
        _draw_card(canvas, sp_box, radius=24)
        _draw_icon_badge(canvas, (pad_x + 24, sp_y + 22), 40, accent, "note")
        draw = ImageDraw.Draw(canvas)
        draw.text((pad_x + 78, sp_y + 26), _fit_text(draw, str(spotlight.get("label") or "Spotlight"), f_card_title, inner_w - 120), font=f_card_title, fill=(255, 255, 255, 255))

        _paste_cover(
            canvas,
            covers.get(spotlight.get("cover_url") or ""),
            (pad_x + 28, sp_y + 88),
            154,
            16,
            accent,
            str(spotlight.get("title") or "♪"),
        )
        draw = ImageDraw.Draw(canvas)
        stx = pad_x + 208
        wave_w = 264
        wave_x = W - pad_x - wave_w - 28
        info_max_w = max(180, wave_x - stx - 20)

        sp_title_raw = str(spotlight.get("title") or "")
        f_sp_t = _load_font(27 if len(sp_title_raw) > 22 else 31, bold=True)
        f_sp_s = _load_font(22, bold=False)
        f_sp_st = _load_font(20, bold=True)
        f_btn = _load_font(19, bold=True)

        draw.text((stx, sp_y + 92), _fit_text(draw, sp_title_raw, f_sp_t, info_max_w), font=f_sp_t, fill=(255, 255, 255, 255))
        draw.text((stx, sp_y + 134), _fit_text(draw, str(spotlight.get("subtitle") or ""), f_sp_s, info_max_w), font=f_sp_s, fill=(184, 192, 208, 230))
        draw.text((stx, sp_y + 168), _fit_text(draw, str(spotlight.get("stat") or ""), f_sp_st, info_max_w), font=f_sp_st, fill=(*accent_bright, 255))

        btn_w, btn_h = 228, 44
        bx, by = stx, sp_y + 204
        draw.rounded_rectangle([bx, by, bx + btn_w, by + btn_h], radius=12, fill=(*accent_deep, 255), outline=(*accent_bright, 120), width=1)
        draw.polygon([(bx + 26, by + 14), (bx + 26, by + 30), (bx + 40, by + 22)], fill=(255, 255, 255, 255))
        draw.text((bx + 52, by + 9), "Ascultă din nou", font=f_btn, fill=(255, 255, 255, 255))

        _draw_spotlight_waveform(canvas, wave_x, sp_y + 104, wave_w, 124, accent, accent_bright)

    # ---------- FOOTER ----------
    draw = ImageDraw.Draw(canvas)
    f_foot = _load_font(18, bold=False)
    sy = footer_y
    sp_logo = _load_real_spotify_logo(target_height=38)
    if sp_logo is not None:
        canvas.alpha_composite(sp_logo, (pad_x, sy - 2))
    else:
        f_sp_brand = _load_font(20, bold=True)
        draw.ellipse([pad_x, sy + 2, pad_x + 28, sy + 30], fill=(29, 185, 84, 255))
        draw.text((pad_x + 38, sy + 2), "Spotify", font=f_sp_brand, fill=(235, 240, 248, 245))

    if show_user_footer:
        user_name = str(data.get("user", {}).get("display_name") or data.get("user", {}).get("id") or "user")
        foot_right = f"Statistici generate pentru @{user_name}  •  Doar tu vezi asta"
        fw = draw.textlength(foot_right, font=f_foot)
        draw.text((W - pad_x - fw, sy + 6), foot_right, font=f_foot, fill=(155, 163, 180, 220))

    dest = Path(out_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(dest, format="PNG", optimize=True)
    return dest
