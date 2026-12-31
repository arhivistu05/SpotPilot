"""Recunoastere vizuala pentru coperte de album (multi-album + surse multiple pe internet).

Functionalitati:
1. Segmentare multi-album: detecteaza automat mai multe coperte intr-o singura poza
   (grile/colaje cu borduri sau componente vizuale pe fundal) si le proceseaza separat.
2. Amprente perceptuale (`dHash`, `vHash`, `aHash` + grila RGB 4x4) pe imaginea intreaga
   si pe crop-ul patrat central.
3. Cautare globala pe internet (fara a depinde de libraria userului):
   - Spotify Global Search (`spotify_search`)
   - iTunes Search API (`itunes`)
   - Deezer Public API (`deezer`)
   - MusicBrainz + Cover Art Archive (`musicbrainz`)
   - Metal Archives (`metal_archives`, cu detectie onesta a protectiei Cloudflare)
   - Optional: libraria Spotify a userului (`include_library=True`)
4. Optional: extractie automata per regiune via Vision LLM (Ollama / Gemini / OpenAI).
"""

from __future__ import annotations

import base64
import html as html_lib
import io
import json
import math
import os
import re
import urllib.parse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from . import library
from .client import SpotifyClient

MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
COVERART_BASE = "https://coverartarchive.org"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
DEEZER_SEARCH_URL = "https://api.deezer.com/search/album"
METAL_ARCHIVES_BASE = "https://www.metal-archives.com"
USER_AGENT = "Spotpilot/0.1.0 (https://github.com/FiredMosquito831/Spotpilot)"

_MA_BAND_ALBUM_RE = re.compile(
    r'<a[^>]+href="([^"]*/bands/[^"]+)"[^>]*>(.*?)</a>.*?'
    r'<a[^>]+href="([^"]*/albums/[^"]+)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_MA_COVER_RE = re.compile(
    r'<a[^>]+id="cover"[^>]+href="([^"]+)"|<img[^>]+id="cover"[^>]+src="([^"]+)"',
    re.IGNORECASE,
)


class VisionError(RuntimeError):
    """Eroare la incarcarea sau procesarea imaginii."""


@dataclass(frozen=True)
class ViewFingerprint:
    dhash: int
    vhash: int
    ahash: int
    color_grid: tuple[float, ...]


@dataclass(frozen=True)
class CoverSignature:
    width: int
    height: int
    dominant_colors: tuple[str, ...]
    full: ViewFingerprint
    center_crop: ViewFingerprint | None = None

    def to_summary(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "aspect_ratio": round(self.width / self.height, 3) if self.height else None,
            "dominant_colors": list(self.dominant_colors),
            "dhash_hex": f"{self.full.dhash:016x}",
            "ahash_hex": f"{self.full.ahash:016x}",
            "has_center_crop": self.center_crop is not None,
        }


def _require_pil():
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise VisionError(
            "Lipseste pachetul `pillow` necesar pentru image recognition. "
            "Instaleaza-l cu: pip install pillow"
        ) from exc
    return Image, ImageOps


def _resampling_filter(Image):
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)


def _image_data(img) -> list[Any]:
    if hasattr(img, "get_flattened_data"):
        return list(img.get_flattened_data())
    return list(img.getdata())


def load_image_bytes(source: str, *, timeout: float = 15.0) -> tuple[bytes, str]:
    """Incarca bytes dintr-o cale locala, file:// URI, http(s):// URL sau data:image/... URI."""
    raw_src = source.strip()
    if not raw_src:
        raise VisionError("Sursa imaginii este goala.")

    if raw_src.startswith("data:image/"):
        header, _, payload = raw_src.partition(",")
        mime = header[5:].split(";")[0] or "image/png"
        if ";base64" not in header:
            raise VisionError("Data URI-urile trebuie sa fie codificate base64.")
        try:
            return base64.b64decode(payload), mime
        except ValueError as exc:
            raise VisionError(f"Data URI base64 invalid: {exc}") from exc

    if raw_src.startswith(("http://", "https://")):
        try:
            resp = httpx.get(
                raw_src,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=timeout,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise VisionError(f"Nu am putut descarca imaginea '{raw_src}': {exc}") from exc
        mime = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
        return resp.content, mime

    if raw_src.startswith("file://"):
        parsed = urllib.parse.urlparse(raw_src)
        path_str = urllib.parse.unquote(parsed.path)
        if os.name == "nt" and path_str.startswith("/") and len(path_str) > 2 and path_str[2] == ":":
            path_str = path_str[1:]
        path = Path(path_str)
    else:
        path = Path(raw_src).expanduser()

    if not path.is_file():
        raise VisionError(f"Fisierul imagine nu exista: {path}")
    suffix = path.suffix.lower()
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".gif": "image/gif",
    }
    return path.read_bytes(), mime_map.get(suffix, "image/jpeg")


def open_image(source: str, *, timeout: float = 15.0):
    Image, ImageOps = _require_pil()
    data, _ = load_image_bytes(source, timeout=timeout)
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        return img.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise VisionError(f"Nu am putut decoda imaginea '{source}': {exc}") from exc


def _dhash(img, size: int = 8) -> int:
    Image, _ = _require_pil()
    gray = img.convert("L").resize((size + 1, size), _resampling_filter(Image))
    pixels = _image_data(gray)
    bits = 0
    for row in range(size):
        offset = row * (size + 1)
        for col in range(size):
            bits = (bits << 1) | int(pixels[offset + col] > pixels[offset + col + 1])
    return bits


def _vhash(img, size: int = 8) -> int:
    Image, _ = _require_pil()
    gray = img.convert("L").resize((size, size + 1), _resampling_filter(Image))
    pixels = _image_data(gray)
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | int(pixels[row * size + col] > pixels[(row + 1) * size + col])
    return bits


def _ahash(img, size: int = 8) -> int:
    Image, _ = _require_pil()
    gray = img.convert("L").resize((size, size), _resampling_filter(Image))
    pixels = _image_data(gray)
    mean = sum(pixels) / len(pixels)
    bits = 0
    for px in pixels:
        bits = (bits << 1) | int(px >= mean)
    return bits


def _color_grid(img, grid: int = 4) -> tuple[float, ...]:
    Image, _ = _require_pil()
    small = img.convert("RGB").resize((grid, grid), _resampling_filter(Image))
    out: list[float] = []
    for r, g, b in _image_data(small):
        out.extend((r / 255.0, g / 255.0, b / 255.0))
    return tuple(out)


def _dominant_colors(img, top_n: int = 4) -> tuple[str, ...]:
    Image, _ = _require_pil()
    small = img.convert("RGB").resize((48, 48), _resampling_filter(Image))
    method = getattr(Image, "Quantize", Image).MEDIANCUT if hasattr(Image, "Quantize") else 0
    quant = small.quantize(colors=top_n, method=method)
    palette = quant.getpalette() or []
    counts = sorted(quant.getcolors() or [], reverse=True)
    hexes: list[str] = []
    for _, idx in counts[:top_n]:
        base = idx * 3
        if base + 2 < len(palette):
            hexes.append(f"#{palette[base]:02x}{palette[base + 1]:02x}{palette[base + 2]:02x}")
    return tuple(hexes)


def _fingerprint_view(img) -> ViewFingerprint:
    return ViewFingerprint(
        dhash=_dhash(img),
        vhash=_vhash(img),
        ahash=_ahash(img),
        color_grid=_color_grid(img),
    )


def compute_signature(img) -> CoverSignature:
    w, h = img.size
    full = _fingerprint_view(img)
    center_crop: ViewFingerprint | None = None
    if w > 0 and h > 0 and (abs(w - h) / max(w, h)) > 0.08:
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        cropped = img.crop((left, top, left + side, top + side))
        center_crop = _fingerprint_view(cropped)
    return CoverSignature(
        width=w,
        height=h,
        dominant_colors=_dominant_colors(img),
        full=full,
        center_crop=center_crop,
    )


def _hamming_similarity(h1: int, h2: int, bits: int = 64) -> float:
    dist = (h1 ^ h2).bit_count()
    return 1.0 - (dist / float(bits))


def _color_similarity(v1: tuple[float, ...], v2: tuple[float, ...]) -> float:
    if not v1 or len(v1) != len(v2):
        return 0.0
    l1 = sum(abs(a - b) for a, b in zip(v1, v2)) / len(v1)
    l1_sim = max(0.0, 1.0 - (l1 * 1.4))
    dot = sum(a * b for a, b in zip(v1, v2))
    n1 = math.sqrt(sum(a * a for a in v1))
    n2 = math.sqrt(sum(b * b for b in v2))
    cos = (dot / (n1 * n2)) if (n1 > 0 and n2 > 0) else 0.0
    return 0.5 * l1_sim + 0.5 * cos


def compare_views(a: ViewFingerprint, b: ViewFingerprint) -> float:
    d_sim = _hamming_similarity(a.dhash, b.dhash)
    v_sim = _hamming_similarity(a.vhash, b.vhash)
    a_sim = _hamming_similarity(a.ahash, b.ahash)
    structure = 0.40 * d_sim + 0.30 * v_sim + 0.30 * a_sim
    color = _color_similarity(a.color_grid, b.color_grid)
    return round(0.75 * structure + 0.25 * color, 4)


def compare_signatures(query_sig: CoverSignature, candidate_sig: CoverSignature) -> float:
    best = compare_views(query_sig.full, candidate_sig.full)
    if query_sig.center_crop is not None:
        best = max(best, compare_views(query_sig.center_crop, candidate_sig.full))
    if candidate_sig.center_crop is not None:
        best = max(best, compare_views(query_sig.full, candidate_sig.center_crop))
    return round(best, 4)


def match_level(score: float) -> str:
    if score >= 0.88:
        return "exact"
    if score >= 0.76:
        return "strong"
    if score >= 0.65:
        return "possible"
    return "weak"


def compare_images(source_a: str, source_b: str) -> dict[str, Any]:
    """Compara vizual doua imagini (cale locala sau URL) si intoarce scorul de similitudine."""
    sig_a = compute_signature(open_image(source_a))
    sig_b = compute_signature(open_image(source_b))
    score = compare_signatures(sig_a, sig_b)
    return {
        "similarity": score,
        "match_level": match_level(score),
        "image_a": sig_a.to_summary(),
        "image_b": sig_b.to_summary(),
    }


# ---------- Segmentare multi-album ----------


def _contiguous_runs(flags: list[bool], min_len: int = 8) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for idx, active in enumerate(flags):
        if active and start is None:
            start = idx
        elif not active and start is not None:
            if idx - start >= min_len:
                runs.append((start, idx))
            start = None
    if start is not None and len(flags) - start >= min_len:
        runs.append((start, len(flags)))
    return runs


def _region_is_informative(img, box: tuple[int, int, int, int]) -> bool:
    x1, y1, x2, y2 = box
    if (x2 - x1) < 36 or (y2 - y1) < 36:
        return False
    crop = img.crop(box).convert("RGB").resize((16, 16))
    pixels = _image_data(crop)
    rs = [p[0] for p in pixels]
    gs = [p[1] for p in pixels]
    bs = [p[2] for p in pixels]
    spread = (max(rs) - min(rs)) + (max(gs) - min(gs)) + (max(bs) - min(bs))
    return spread >= 32


def _detect_grid_regions(img) -> list[tuple[int, int, int, int]]:
    """Detecteaza colaje/grile cu borduri uniforme (ex. Topster, grile Spotify)."""
    w, h = img.size
    if w < 120 or h < 120:
        return []
    scale = min(1.0, 240.0 / max(w, h))
    sw = max(24, int(w * scale))
    sh = max(24, int(h * scale))
    small = img.convert("RGB").resize((sw, sh))
    px = _image_data(small)

    row_active: list[bool] = []
    for y in range(sh):
        row = px[y * sw:(y + 1) * sw]
        mean_r = sum(p[0] for p in row) / sw
        mean_g = sum(p[1] for p in row) / sw
        mean_b = sum(p[2] for p in row) / sw
        mad = sum(abs(p[0] - mean_r) + abs(p[1] - mean_g) + abs(p[2] - mean_b) for p in row) / (3.0 * sw)
        row_active.append(mad > 7.5)

    col_active: list[bool] = []
    for x in range(sw):
        col = [px[y * sw + x] for y in range(sh)]
        mean_r = sum(p[0] for p in col) / sh
        mean_g = sum(p[1] for p in col) / sh
        mean_b = sum(p[2] for p in col) / sh
        mad = sum(abs(p[0] - mean_r) + abs(p[1] - mean_g) + abs(p[2] - mean_b) for p in col) / (3.0 * sh)
        col_active.append(mad > 7.5)

    y_runs = _contiguous_runs(row_active, min_len=max(10, sh // 10))
    x_runs = _contiguous_runs(col_active, min_len=max(10, sw // 10))
    if len(y_runs) * len(x_runs) <= 1:
        return []

    boxes: list[tuple[int, int, int, int]] = []
    for y1, y2 in y_runs:
        for x1, x2 in x_runs:
            box = (
                max(0, int(x1 / scale)),
                max(0, int(y1 / scale)),
                min(w, int(math.ceil(x2 / scale))),
                min(h, int(math.ceil(y2 / scale))),
            )
            if _region_is_informative(img, box):
                boxes.append(box)
    return boxes if len(boxes) >= 2 else []


def _detect_salient_boxes(img) -> list[tuple[int, int, int, int]]:
    """Detecteaza mai multe coperte separate pe un fundal (ex. viniluri/CD-uri pe masa)."""
    w, h = img.size
    if w < 120 or h < 120:
        return []
    scale = min(1.0, 140.0 / max(w, h))
    sw = max(24, int(w * scale))
    sh = max(24, int(h * scale))
    small = img.convert("RGB").resize((sw, sh))
    px = _image_data(small)

    # Estimam culoarea fundalului din pixelii de pe marginile imaginii
    border_px: list[tuple[int, int, int]] = []
    for x in range(sw):
        border_px.append(px[x])
        border_px.append(px[(sh - 1) * sw + x])
    for y in range(sh):
        border_px.append(px[y * sw])
        border_px.append(px[y * sw + (sw - 1)])
    bg_r = sorted(p[0] for p in border_px)[len(border_px) // 2]
    bg_g = sorted(p[1] for p in border_px)[len(border_px) // 2]
    bg_b = sorted(p[2] for p in border_px)[len(border_px) // 2]

    mask = [False] * (sw * sh)
    for y in range(sh):
        for x in range(sw):
            r, g, b = px[y * sw + x]
            bg_diff = abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b)
            # Gradient local pentru a pastra coperte care au culori apropiate de fundal
            grad = 0
            if x + 1 < sw:
                nr, ng, nb = px[y * sw + x + 1]
                grad = max(grad, abs(r - nr) + abs(g - ng) + abs(b - nb))
            if y + 1 < sh:
                nr, ng, nb = px[(y + 1) * sw + x]
                grad = max(grad, abs(r - nr) + abs(g - ng) + abs(b - nb))
            mask[y * sw + x] = (bg_diff > 48) or (grad > 36)

    visited = [False] * (sw * sh)
    min_pixels = max(25, int(sw * sh * 0.035))
    raw_boxes: list[tuple[int, int, int, int]] = []

    for y in range(sh):
        for x in range(sw):
            idx = y * sw + x
            if not mask[idx] or visited[idx]:
                continue
            q: deque[tuple[int, int]] = deque([(x, y)])
            visited[idx] = True
            min_x = max_x = x
            min_y = max_y = y
            count = 0
            while q:
                cx, cy = q.popleft()
                count += 1
                if cx < min_x:
                    min_x = cx
                if cx > max_x:
                    max_x = cx
                if cy < min_y:
                    min_y = cy
                if cy > max_y:
                    max_y = cy
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < sw and 0 <= ny < sh:
                        nidx = ny * sw + nx
                        if mask[nidx] and not visited[nidx]:
                            visited[nidx] = True
                            q.append((nx, ny))
            if count >= min_pixels:
                bw = max_x - min_x + 1
                bh = max_y - min_y + 1
                if bw >= 8 and bh >= 8:
                    raw_boxes.append((
                        max(0, int(min_x / scale)),
                        max(0, int(min_y / scale)),
                        min(w, int(math.ceil((max_x + 1) / scale))),
                        min(h, int(math.ceil((max_y + 1) / scale))),
                    ))

    informative = [b for b in raw_boxes if _region_is_informative(img, b)]
    informative.sort(key=lambda b: (b[1] // max(1, h // 6), b[0]))
    return informative if len(informative) >= 2 else []


def _detect_square_edge_boxes(img, *, max_regions: int = 9, offset_xy: tuple[int, int] = (0, 0)) -> list[tuple[int, int, int, int]]:
    """Detecteaza coperte patrate suprapuse peste o poza/fundal complex (ex. meme/screenshot)."""
    w, h = img.size
    if w < 140 or h < 140:
        return []
    scale = min(1.0, 220.0 / max(w, h))
    sw = max(40, int(w * scale))
    sh = max(40, int(h * scale))
    small = img.convert("RGB").resize((sw, sh))
    px = _image_data(small)

    dx = [0] * (sw * sh)
    dy = [0] * (sw * sh)
    for y in range(sh):
        row_off = y * sw
        for x in range(sw):
            r, g, b = px[row_off + x]
            if x > 0:
                pr, pg, pb = px[row_off + x - 1]
                dx[row_off + x] = abs(r - pr) + abs(g - pg) + abs(b - pb)
            if y > 0:
                pr, pg, pb = px[(y - 1) * sw + x]
                dy[row_off + x] = abs(r - pr) + abs(g - pg) + abs(b - pb)

    row_ps = [[0] * (sw + 1) for _ in range(sh)]
    for y in range(sh):
        acc = 0
        row_off = y * sw
        for x in range(sw):
            acc += 1 if dy[row_off + x] >= 28 else 0
            row_ps[y][x + 1] = acc

    col_ps = [[0] * (sh + 1) for _ in range(sw)]
    for x in range(sw):
        acc = 0
        for y in range(sh):
            acc += 1 if dx[y * sw + x] >= 28 else 0
            col_ps[x][y + 1] = acc

    base_dim = min(sw, sh)
    min_s = max(24, int(base_dim * 0.24))
    max_s = max(min_s + 2, int(base_dim * 0.44))
    sizes = sorted({int(min_s + i * (max_s - min_s) / 6.0) for i in range(7)}, reverse=True)
    stride = max(2, min_s // 10)

    def _edge_ratio_h(y: int, x1: int, x2: int) -> float:
        best = 0
        for yy in range(max(0, y - 1), min(sh, y + 2)):
            cnt = row_ps[yy][x2] - row_ps[yy][x1]
            if cnt > best:
                best = cnt
        return best / float(max(1, x2 - x1))

    def _edge_ratio_v(x: int, y1: int, y2: int) -> float:
        best = 0
        for xx in range(max(0, x - 1), min(sw, x + 2)):
            cnt = col_ps[xx][y2] - col_ps[xx][y1]
            if cnt > best:
                best = cnt
        return best / float(max(1, y2 - y1))

    ox, oy = offset_xy
    candidates: list[tuple[float, tuple[int, int, int, int]]] = []
    for s in sizes:
        for y1 in range(1, sh - s - 1, stride):
            y2 = y1 + s
            for x1 in range(1, sw - s - 1, stride):
                x2 = x1 + s
                top = _edge_ratio_h(y1, x1, x2)
                bot = _edge_ratio_h(y2, x1, x2)
                left = _edge_ratio_v(x1, y1, y2)
                right = _edge_ratio_v(x2, y1, y2)
                sides = sorted((top, bot, left, right), reverse=True)
                if sides[2] < 0.48 or sides[0] < 0.62:
                    continue
                border_score = ((sides[0] + sides[1] + sides[2] + 0.5 * sides[3]) / 3.5) * (0.9 + 0.1 * (s / max_s))
                sample_pts = []
                step = max(2, s // 6)
                for sy in range(y1 + 2, y2 - 1, step):
                    for sx in range(x1 + 2, x2 - 1, step):
                        sample_pts.append(px[sy * sw + sx])
                if not sample_pts:
                    continue
                white_or_black = sum(
                    1 for (r, g, b) in sample_pts if (r > 235 and g > 235 and b > 235) or (r < 15 and g < 15 and b < 15)
                ) / len(sample_pts)
                if white_or_black > 0.72:
                    continue
                full_box = (
                    ox + max(0, int(x1 / scale)),
                    oy + max(0, int(y1 / scale)),
                    ox + min(w, int(math.ceil(x2 / scale))),
                    oy + min(h, int(math.ceil(y2 / scale))),
                )
                local_box = (full_box[0] - ox, full_box[1] - oy, full_box[2] - ox, full_box[3] - oy)
                if _region_is_informative(img, local_box):
                    candidates.append((border_score, full_box))

    if len(candidates) < 2:
        return []

    candidates.sort(key=lambda item: item[0], reverse=True)
    selected: list[tuple[int, int, int, int]] = []
    for _, box in candidates:
        bx1, by1, bx2, by2 = box
        b_area = max(1, (bx2 - bx1) * (by2 - by1))
        overlap = False
        for sx1, sy1, sx2, sy2 in selected:
            ix1, iy1 = max(bx1, sx1), max(by1, sy1)
            ix2, iy2 = min(bx2, sx2), min(by2, sy2)
            if ix2 > ix1 and iy2 > iy1:
                inter = (ix2 - ix1) * (iy2 - iy1)
                s_area = max(1, (sx2 - sx1) * (sy2 - sy1))
                if inter / float(min(b_area, s_area)) > 0.25:
                    overlap = True
                    break
        if not overlap:
            selected.append(box)
            if len(selected) >= max_regions:
                break

    selected.sort(key=lambda b: (b[1] // max(1, h // 8), b[0]))
    return selected if len(selected) >= 2 else []


def _is_album_aspect(box: tuple[int, int, int, int]) -> bool:
    bw = box[2] - box[0]
    bh = box[3] - box[1]
    if bw <= 0 or bh <= 0:
        return False
    ratio = bw / float(bh)
    return 0.65 <= ratio <= 1.55


def detect_cover_regions(img, *, max_regions: int = 9) -> list[tuple[int, int, int, int]]:
    """Returneaza lista de bounding boxes `(x1, y1, x2, y2)` pentru una sau mai multe coperte."""
    w, h = img.size

    # 1. Colaje/grile curate cu borduri uniforme (ex. Topster)
    grid = _detect_grid_regions(img)
    if len(grid) >= 2:
        # Daca sunt doar benzi late/UI (ex. screenshot telefon cu meme), cautam coperte patrate inauntru
        if all(_is_album_aspect(b) for b in grid):
            return grid[:max_regions]
        inner_squares: list[tuple[int, int, int, int]] = []
        for b in grid:
            if _is_album_aspect(b):
                sub = img.crop(b)
                found = _detect_square_edge_boxes(sub, max_regions=max_regions, offset_xy=(b[0], b[1]))
                if len(found) >= 2:
                    inner_squares.extend(found)
        if len(inner_squares) >= 2:
            return inner_squares[:max_regions]

    # 2. Coperte separate pe fundal uniform (ex. viniluri pe masa)
    salient = _detect_salient_boxes(img)
    if len(salient) >= 2 and all(_is_album_aspect(b) for b in salient):
        return salient[:max_regions]

    # 3. Coperte patrate suprapuse peste fundal complex (ex. screenshot meme fara borduri uniforme)
    squares = _detect_square_edge_boxes(img, max_regions=max_regions)
    if len(squares) >= 2:
        return squares

    if len(salient) >= 2:
        return salient[:max_regions]
    if len(grid) >= 2:
        return grid[:max_regions]

    # Fallback pentru benzi panoramice (2+ coperte lipite una langa alta fara bordura)
    if w > 0 and h > 0 and (w / h) >= 1.85:
        n = min(max_regions, max(2, round(w / h)))
        step = w / n
        boxes = [(int(i * step), 0, int((i + 1) * step), h) for i in range(n)]
        boxes = [b for b in boxes if _region_is_informative(img, b)]
        if len(boxes) >= 2:
            return boxes
    if w > 0 and h > 0 and (h / w) >= 1.85:
        n = min(max_regions, max(2, round(h / w)))
        step = h / n
        boxes = [(0, int(i * step), w, int((i + 1) * step)) for i in range(n)]
        boxes = [b for b in boxes if _region_is_informative(img, b)]
        if len(boxes) >= 2:
            return boxes

    return [(0, 0, w, h)]


# ---------- Vision LLM optional (single + multi-album) ----------


def _image_to_png_b64(img) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _vision_hint_from_env(image_bytes: bytes, mime: str) -> dict[str, Any] | None:
    """Hook optional pentru CLI standalone: extrage unul sau mai multe albume via Ollama/Gemini/OpenAI."""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    prompt = (
        "Identify all music albums or singles visible in this image. "
        "Reply ONLY with valid JSON: "
        '{"albums": [{"artist": "...", "album": "...", "query": "...", "text_on_cover": "..."}]}. '
        "If only one cover is shown, return a 1-element albums array."
    )

    def _parse(text: str) -> dict[str, Any] | None:
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            return None
        if isinstance(parsed.get("albums"), list):
            clean_list = []
            for item in parsed["albums"]:
                if isinstance(item, dict):
                    clean = {k: str(v).strip() for k, v in item.items() if v}
                    if clean:
                        clean_list.append(clean)
            if clean_list:
                return {"albums": clean_list}
        single = {k: str(v).strip() for k, v in parsed.items() if v and k != "albums"}
        return {"albums": [single]} if single else None

    ollama_host = os.environ.get("OLLAMA_HOST", "").strip()
    vision_model = os.environ.get("SPOTPILOT_VISION_MODEL", "").strip()
    if ollama_host and vision_model:
        try:
            resp = httpx.post(
                f"{ollama_host.rstrip('/')}/api/chat",
                json={
                    "model": vision_model,
                    "stream": False,
                    "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                    "format": "json",
                },
                timeout=30.0,
            )
            if resp.status_code < 400:
                res = _parse(resp.json().get("message", {}).get("content", ""))
                if res:
                    return res
        except Exception:
            pass

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        model = vision_model or "gemini-2.5-flash"
        try:
            resp = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": gemini_key},
                json={
                    "contents": [{
                        "parts": [
                            {"text": prompt},
                            {"inline_data": {"mime_type": mime, "data": b64}},
                        ]
                    }],
                    "generationConfig": {"responseMimeType": "application/json"},
                },
                timeout=30.0,
            )
            if resp.status_code < 400:
                res = _parse(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
                if res:
                    return res
        except Exception:
            pass

    openai_key = (os.environ.get("SPOTPILOT_VISION_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if openai_key:
        base = os.environ.get("SPOTPILOT_VISION_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = vision_model or "gpt-4o-mini"
        try:
            resp = httpx.post(
                f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={
                    "model": model,
                    "response_format": {"type": "json_object"},
                    "messages": [{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        ],
                    }],
                },
                timeout=30.0,
            )
            if resp.status_code < 400:
                res = _parse(resp.json()["choices"][0]["message"]["content"])
                if res:
                    return res
        except Exception:
            pass

    return None


# ---------- Surse externe de pe internet ----------


def search_itunes_covers(
    query: str,
    *,
    limit: int = 8,
    url: str | None = None,
    timeout: float = 10.0,
) -> tuple[list[dict[str, Any]], str]:
    """Cauta albume in iTunes Search API (catalog global Apple Music, fara auth)."""
    q = query.strip()
    if not q:
        return [], "skipped"
    endpoint = (url or os.environ.get("SPOTPILOT_ITUNES_URL") or ITUNES_SEARCH_URL).strip()
    try:
        resp = httpx.get(
            endpoint,
            params={"term": q, "entity": "album", "limit": min(max(1, limit), 15)},
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return [], f"http_{resp.status_code}"
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return [], f"error: {type(exc).__name__}"

    candidates: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        art = str(item.get("artworkUrl100") or item.get("artworkUrl60") or "").strip()
        if not art:
            continue
        art_300 = re.sub(r"/\d+x\d+bb\.", "/300x300bb.", art)
        candidates.append({
            "source": "itunes",
            "album_id": str(item.get("collectionId") or ""),
            "album_name": item.get("collectionName"),
            "artists": [item["artistName"]] if item.get("artistName") else [],
            "release_date": str(item.get("releaseDate") or "")[:10] or None,
            "album_type": "album",
            "genre": item.get("primaryGenreName"),
            "cover_url": art_300,
            "uri": None,
            "url": item.get("collectionViewUrl"),
        })
    return candidates, "ok"


def search_deezer_covers(
    query: str,
    *,
    limit: int = 8,
    url: str | None = None,
    timeout: float = 10.0,
) -> tuple[list[dict[str, Any]], str]:
    """Cauta albume in Deezer Public API (catalog global, fara auth)."""
    q = query.strip()
    if not q:
        return [], "skipped"
    endpoint = (url or os.environ.get("SPOTPILOT_DEEZER_URL") or DEEZER_SEARCH_URL).strip()
    try:
        resp = httpx.get(
            endpoint,
            params={"q": q, "limit": min(max(1, limit), 15)},
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return [], f"http_{resp.status_code}"
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return [], f"error: {type(exc).__name__}"

    candidates: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        cover = str(item.get("cover_medium") or item.get("cover_big") or item.get("cover") or "").strip()
        if not cover:
            continue
        artist = (item.get("artist") or {}).get("name")
        candidates.append({
            "source": "deezer",
            "album_id": str(item.get("id") or ""),
            "album_name": item.get("title"),
            "artists": [artist] if artist else [],
            "release_date": None,
            "album_type": item.get("record_type") or "album",
            "cover_url": cover,
            "uri": None,
            "url": item.get("link"),
        })
    return candidates, "ok"


def search_musicbrainz_covers(
    query: str,
    *,
    limit: int = 8,
    base_url: str | None = None,
    coverart_base_url: str | None = None,
    timeout: float = 12.0,
) -> tuple[list[dict[str, Any]], str]:
    """Cauta release-group-uri pe MusicBrainz si construieste candidati Cover Art Archive."""
    q = query.strip()
    if not q:
        return [], "skipped"
    mb_base = (base_url or os.environ.get("SPOTPILOT_MUSICBRAINZ_URL") or MUSICBRAINZ_BASE).rstrip("/")
    caa_base = (coverart_base_url or os.environ.get("SPOTPILOT_COVERART_URL") or COVERART_BASE).rstrip("/")
    try:
        resp = httpx.get(
            f"{mb_base}/release-group",
            params={"query": q, "fmt": "json", "limit": min(max(1, limit), 15)},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
        )
        if resp.status_code >= 400:
            return [], f"http_{resp.status_code}"
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return [], f"error: {type(exc).__name__}"

    candidates: list[dict[str, Any]] = []
    for rg in data.get("release-groups") or []:
        mbid = rg.get("id")
        title = rg.get("title")
        if not mbid or not title:
            continue
        credits = rg.get("artist-credit") or []
        artists = [
            c.get("name") or (c.get("artist") or {}).get("name")
            for c in credits
            if isinstance(c, dict)
        ]
        artists = [a for a in artists if a]
        candidates.append({
            "source": "musicbrainz",
            "album_id": None,
            "musicbrainz_id": mbid,
            "album_name": title,
            "artists": artists,
            "release_date": rg.get("first-release-date"),
            "album_type": rg.get("primary-type"),
            "cover_url": f"{caa_base}/release-group/{mbid}/front-250",
            "uri": None,
            "url": f"https://musicbrainz.org/release-group/{mbid}",
        })
    return candidates, "ok"


def _strip_tags(raw: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", raw)).strip()


def _is_cloudflare_challenge(resp: httpx.Response) -> bool:
    if resp.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    txt = resp.text[:2000].lower()
    return "challenges.cloudflare.com" in txt or "_cf_chl_opt" in txt


def search_metal_archives_covers(
    query: str,
    *,
    limit: int = 5,
    base_url: str | None = None,
    timeout: float = 10.0,
) -> tuple[list[dict[str, Any]], str]:
    """Cauta albume pe Encyclopaedia Metallum (metal-archives.com).

    Daca serverul raspunde cu Cloudflare anti-bot challenge, se opreste curat si raporteaza
    `blocked_by_cloudflare` (nu ocoleste protectii anti-bot).
    """
    q = query.strip()
    if not q:
        return [], "skipped"
    ma_base = (base_url or os.environ.get("SPOTPILOT_METAL_ARCHIVES_URL") or METAL_ARCHIVES_BASE).rstrip("/")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Spotpilot/0.1.0",
        "Accept": "application/json, text/html",
    }
    try:
        resp = httpx.get(
            f"{ma_base}/search/ajax-album-search/",
            params={"field": "title", "query": q},
            headers=headers,
            follow_redirects=True,
            timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001
        return [], f"error: {type(exc).__name__}"

    if _is_cloudflare_challenge(resp):
        return [], "blocked_by_cloudflare"
    if resp.status_code >= 400:
        return [], f"http_{resp.status_code}"

    try:
        payload = resp.json()
    except ValueError:
        return [], "invalid_json"

    rows = payload.get("aaData") or []
    candidates: list[dict[str, Any]] = []
    for row in rows[: min(max(1, limit), 8)]:
        if not isinstance(row, list) or len(row) < 2:
            continue
        joined = " ".join(str(x) for x in row[:2])
        m = _MA_BAND_ALBUM_RE.search(joined)
        if not m:
            continue
        artist_name = _strip_tags(m.group(2))
        album_url = urllib.parse.urljoin(f"{ma_base}/", m.group(3))
        album_name = _strip_tags(m.group(4))
        release_type = _strip_tags(str(row[2])) if len(row) > 2 else "album"
        release_date = _strip_tags(str(row[3])) if len(row) > 3 else None

        cover_url = None
        try:
            page = httpx.get(album_url, headers=headers, follow_redirects=True, timeout=timeout)
            if _is_cloudflare_challenge(page):
                return candidates, "blocked_by_cloudflare"
            if page.status_code < 400:
                cm = _MA_COVER_RE.search(page.text)
                if cm:
                    cover_url = urllib.parse.urljoin(album_url, cm.group(1) or cm.group(2))
        except Exception:
            pass

        if cover_url:
            candidates.append({
                "source": "metal_archives",
                "album_id": None,
                "album_name": album_name,
                "artists": [artist_name] if artist_name else [],
                "release_date": release_date,
                "album_type": release_type.lower(),
                "cover_url": cover_url,
                "uri": None,
                "url": album_url,
            })

    return candidates, "ok"


def _gather_library_candidates(client: SpotifyClient, *, max_per_source: int = 20) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    try:
        for alb in library.saved_albums(client, max_items=max_per_source):
            if alb.get("cover_url"):
                candidates.append({
                    "source": "library_albums",
                    "album_id": alb.get("id"),
                    "album_name": alb.get("name"),
                    "artists": alb.get("artists") or [],
                    "release_date": alb.get("release_date"),
                    "album_type": alb.get("album_type"),
                    "cover_url": alb.get("cover_url"),
                    "uri": alb.get("uri"),
                    "url": alb.get("url"),
                })
    except Exception:
        pass

    try:
        for tr in library.liked_tracks(client, max_items=max_per_source):
            if tr.get("cover_url") and tr.get("album"):
                candidates.append({
                    "source": "library_liked",
                    "album_id": tr.get("album_id"),
                    "album_name": tr.get("album"),
                    "artists": tr.get("artists") or [],
                    "release_date": tr.get("release_date"),
                    "album_type": "album",
                    "cover_url": tr.get("cover_url"),
                    "uri": (f"spotify:album:{tr['album_id']}" if tr.get("album_id") else tr.get("uri")),
                    "url": (f"https://open.spotify.com/album/{tr['album_id']}" if tr.get("album_id") else tr.get("url")),
                })
    except Exception:
        pass

    try:
        for tr in library.top_items(client, item_type="tracks", limit=min(20, max_per_source)):
            if tr.get("cover_url") and tr.get("album"):
                candidates.append({
                    "source": "library_top",
                    "album_id": tr.get("album_id"),
                    "album_name": tr.get("album"),
                    "artists": tr.get("artists") or [],
                    "release_date": tr.get("release_date"),
                    "album_type": "album",
                    "cover_url": tr.get("cover_url"),
                    "uri": (f"spotify:album:{tr['album_id']}" if tr.get("album_id") else tr.get("uri")),
                    "url": (f"https://open.spotify.com/album/{tr['album_id']}" if tr.get("album_id") else tr.get("url")),
                })
    except Exception:
        pass

    return candidates


def _gather_spotify_search_candidates(client: SpotifyClient, query: str, *, limit: int = 8) -> tuple[list[dict[str, Any]], str]:
    candidates: list[dict[str, Any]] = []
    try:
        res = library.search(client, query, types=("album", "track"), limit=limit)
    except Exception as exc:  # noqa: BLE001
        return [], f"error: {type(exc).__name__}"
    for alb in res.get("albums") or []:
        if alb.get("cover_url"):
            candidates.append({
                "source": "spotify_search",
                "album_id": alb.get("id"),
                "album_name": alb.get("name"),
                "artists": alb.get("artists") or [],
                "release_date": alb.get("release_date"),
                "album_type": alb.get("album_type"),
                "cover_url": alb.get("cover_url"),
                "uri": alb.get("uri"),
                "url": alb.get("url"),
            })
    for tr in res.get("tracks") or []:
        if tr.get("cover_url") and tr.get("album"):
            candidates.append({
                "source": "spotify_search",
                "album_id": tr.get("album_id"),
                "album_name": tr.get("album"),
                "artists": tr.get("artists") or [],
                "release_date": tr.get("release_date"),
                "album_type": "album",
                "cover_url": tr.get("cover_url"),
                "uri": (f"spotify:album:{tr['album_id']}" if tr.get("album_id") else tr.get("uri")),
                "url": (f"https://open.spotify.com/album/{tr['album_id']}" if tr.get("album_id") else tr.get("url")),
            })
    return candidates, "ok"


def _dedupe_candidates(items: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = str(
            item.get("cover_url")
            or f"{item.get('source')}::{item.get('album_id') or item.get('musicbrainz_id') or item.get('album_name')}"
        ).lower()
        if key in seen or not item.get("cover_url"):
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= cap:
            break
    return out


def _gather_candidates_for_queries(
    client: SpotifyClient | None,
    queries: list[str],
    *,
    include_library: bool,
    include_spotify_search: bool,
    include_itunes: bool,
    include_deezer: bool,
    include_musicbrainz: bool,
    include_metal_archives: bool,
    max_candidates: int,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    per_query_buckets: dict[str, list[dict[str, Any]]] = {q.strip(): [] for q in queries if q and q.strip()}
    source_status: dict[str, str] = {}
    clean_queries = list(per_query_buckets.keys())

    tasks: dict[tuple[str, str], Any] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for q in clean_queries:
            if include_spotify_search and client is not None:
                tasks[("spotify_search", q)] = pool.submit(_gather_spotify_search_candidates, client, q, limit=5)
            if include_itunes:
                tasks[("itunes", q)] = pool.submit(search_itunes_covers, q, limit=4)
            if include_deezer:
                tasks[("deezer", q)] = pool.submit(search_deezer_covers, q, limit=4)
            if include_musicbrainz:
                tasks[("musicbrainz", q)] = pool.submit(search_musicbrainz_covers, q, limit=4)
            if include_metal_archives:
                tasks[("metal_archives", q)] = pool.submit(search_metal_archives_covers, q, limit=3)

        for (src_name, q), fut in tasks.items():
            try:
                items, st = fut.result()
                per_query_buckets[q].extend(items)
                prev = source_status.get(src_name)
                if prev != "ok":
                    source_status[src_name] = st
            except Exception as exc:  # noqa: BLE001
                source_status.setdefault(src_name, f"error: {type(exc).__name__}")

    # Round-robin interleaving ca fiecare query din multi-album sa primeasca candidati in buget
    interleaved: list[dict[str, Any]] = []
    buckets = list(per_query_buckets.values())
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for b in buckets:
            if i < len(b):
                interleaved.append(b[i])

    if include_library and client is not None:
        lib_items = _gather_library_candidates(client, max_per_source=20)
        interleaved.extend(lib_items)
        source_status["library"] = "ok" if lib_items else "empty"

    effective_cap = max(max_candidates, 12 * max(1, len(clean_queries)))
    return _dedupe_candidates(interleaved, effective_cap), source_status


def _download_candidate_signature(candidate: dict[str, Any]) -> tuple[dict[str, Any], CoverSignature] | None:
    try:
        cand_img = open_image(str(candidate["cover_url"]), timeout=8.0)
        return candidate, compute_signature(cand_img)
    except Exception:
        return None


def _attach_spotify_link_if_missing(client: SpotifyClient | None, match: dict[str, Any]) -> None:
    if client is None or match.get("uri") or match.get("spotify_uri"):
        return
    q = " ".join(p for p in (" ".join(match.get("artists") or []), match.get("album_name") or "") if p).strip()
    if not q:
        return
    try:
        sp = library.search(client, q, types=("album",), limit=2)
        sp_albums = sp.get("albums") or []
        if sp_albums:
            match["spotify_uri"] = sp_albums[0].get("uri")
            match["spotify_url"] = sp_albums[0].get("url")
    except Exception:
        pass


def identify_cover(
    client: SpotifyClient | None,
    image_source: str,
    *,
    query_hint: str | None = None,
    query_hints: list[str] | None = None,
    artist_hint: str | None = None,
    multi_cover: bool = True,
    max_regions: int = 9,
    include_library: bool = False,
    include_spotify_search: bool = True,
    include_itunes: bool = True,
    include_deezer: bool = True,
    include_musicbrainz: bool = True,
    include_metal_archives: bool = True,
    max_candidates: int = 40,
    top_k: int = 5,
) -> dict[str, Any]:
    """Identifica unul sau mai multe albume dintr-o poza de coperta folosind surse globale de pe internet."""
    img_bytes, mime = load_image_bytes(image_source)
    Image, ImageOps = _require_pil()
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(img_bytes))).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise VisionError(f"Nu am putut decoda imaginea '{image_source}': {exc}") from exc

    # Construim lista de indicii (multi-query suportat via `query_hints` sau delimitatori `;` / newline)
    hint_list: list[str] = []
    for h in (query_hints or []):
        if h and h.strip():
            hint_list.append(h.strip())
    if query_hint and query_hint.strip():
        parts = [p.strip() for p in re.split(r"[;\n]+", query_hint.strip()) if p.strip()]
        hint_list.extend(parts)

    eff_artist = (artist_hint or "").strip()
    if eff_artist:
        if not hint_list:
            hint_list = [eff_artist]
        else:
            hint_list = [
                h if eff_artist.lower() in h.lower() else f"{eff_artist} {h}"
                for h in hint_list
            ]

    boxes = detect_cover_regions(img, max_regions=max_regions) if multi_cover else [(0, 0, *img.size)]
    is_multi = len(boxes) > 1

    vision_hint: dict[str, Any] | None = None
    if not hint_list:
        vision_hint = _vision_hint_from_env(img_bytes, mime)
        if vision_hint and isinstance(vision_hint.get("albums"), list):
            for alb in vision_hint["albums"]:
                q = (
                    alb.get("query")
                    or " ".join(p for p in (alb.get("artist"), alb.get("album")) if p)
                    or alb.get("text_on_cover", "")
                ).strip()
                if q:
                    hint_list.append(q)

        # Daca e multi-album si Vision nu a extras toate regiunile, putem intreba per crop (doar cand Vision e configurat)
        if is_multi and len(hint_list) < len(boxes) and (
            os.environ.get("OLLAMA_HOST") or os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY") or os.environ.get("SPOTPILOT_VISION_API_KEY")
        ):
            per_crop_queries: list[str] = []
            for box in boxes:
                crop_b64 = _image_to_png_b64(img.crop(box))
                vh = _vision_hint_from_env(base64.b64decode(crop_b64), "image/png")
                if vh and vh.get("albums"):
                    alb = vh["albums"][0]
                    q = (
                        alb.get("query")
                        or " ".join(p for p in (alb.get("artist"), alb.get("album")) if p)
                        or alb.get("text_on_cover", "")
                    ).strip()
                    if q:
                        per_crop_queries.append(q)
            if per_crop_queries:
                hint_list.extend(per_crop_queries)

    # Deduplicam hint-urile pastrand ordinea
    hint_list = list(dict.fromkeys(hint_list))

    candidates, source_status = _gather_candidates_for_queries(
        client,
        hint_list,
        include_library=include_library,
        include_spotify_search=include_spotify_search,
        include_itunes=include_itunes,
        include_deezer=include_deezer,
        include_musicbrainz=include_musicbrainz,
        include_metal_archives=include_metal_archives,
        max_candidates=max_candidates,
    )

    # Descarcam si amprentam fiecare candidat o singura data, apoi scoram toate regiunile rapid in memorie
    candidate_sigs: list[tuple[dict[str, Any], CoverSignature]] = []
    if candidates:
        with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as pool:
            futs = [pool.submit(_download_candidate_signature, c) for c in candidates]
            for fut in as_completed(futs):
                pair = fut.result()
                if pair is not None:
                    candidate_sigs.append(pair)

    region_results: list[dict[str, Any]] = []
    for idx, box in enumerate(boxes, start=1):
        crop_img = img.crop(box) if is_multi else img
        q_sig = compute_signature(crop_img)
        scored: list[dict[str, Any]] = []
        for cand, c_sig in candidate_sigs:
            score = compare_signatures(q_sig, c_sig)
            item = dict(cand)
            item["similarity"] = score
            item["match_level"] = match_level(score)
            scored.append(item)
        scored.sort(key=lambda x: x["similarity"], reverse=True)
        top_matches = scored[: max(1, top_k)]
        if top_matches:
            _attach_spotify_link_if_missing(client, top_matches[0])

        best_score = top_matches[0]["similarity"] if top_matches else 0.0
        if best_score >= 0.76:
            r_status = "matched"
        elif best_score >= 0.65:
            r_status = "possible"
        elif not hint_list:
            r_status = "needs_hint_or_vision"
        else:
            r_status = "no_strong_match"

        region_results.append({
            "region_index": idx,
            "bbox": list(box),
            "status": r_status,
            "image_info": q_sig.to_summary(),
            "best_match": top_matches[0] if top_matches else None,
            "matches": top_matches,
        })

    # Compatibilitate + sumar clar pentru single vs multi-album
    overall_matched = any(r["status"] == "matched" for r in region_results)
    overall_possible = any(r["status"] == "possible" for r in region_results)
    if overall_matched:
        overall_status = "matched"
    elif overall_possible:
        overall_status = "possible"
    elif not hint_list:
        overall_status = "needs_hint_or_vision"
    else:
        overall_status = "no_strong_match"

    first = region_results[0]
    result: dict[str, Any] = {
        "mode": "multi" if is_multi else "single",
        "status": overall_status,
        "regions_detected": len(region_results),
        "image_info": compute_signature(img).to_summary() if is_multi else first["image_info"],
        "hints_used": {
            "query_hints": hint_list,
            "vision_hint": vision_hint,
        },
        "source_status": source_status,
        "candidates_checked": len(candidates),
        "candidates_scored": len(candidate_sigs),
        "regions": region_results,
        "matches": first["matches"],
    }
    if overall_status == "needs_hint_or_vision":
        result["next_step"] = (
            "Nu exista `query_hint` / `query_hints` si nici un model Vision configurat pentru cautarea globala pe internet. "
            "Paseaza indicii pentru fiecare coperta (`query_hints=['Artist Album 1', 'Artist Album 2']`) sau "
            "configureaza `GEMINI_API_KEY` / `OPENAI_API_KEY` / `OLLAMA_HOST` + `SPOTPILOT_VISION_MODEL`."
        )
    return result
