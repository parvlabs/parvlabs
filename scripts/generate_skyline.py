import math
import os
import re
import shutil
import subprocess
import urllib.request
from datetime import datetime, timezone
from PIL import Image, ImageDraw, ImageFont

# --- Palette & Theme (Deep Navy + Electric Cyan) ---
BG_CARD = (15, 25, 37)       # #0f1925
BG_STAGE = (10, 17, 26)      # #0a111a
BORDER_COL = (34, 54, 79)    # #22364f
FG_TEXT = (240, 249, 255)    # #f0f9ff
MUTED_TEXT = (100, 116, 139) # #64748b
ACCENT = (56, 189, 248)      # #38bdf8

LEVEL_COLORS = [
    (22, 34, 51),    # Level 0: #162233
    (14, 58, 92),    # Level 1: #0e3a5c
    (2, 132, 199),   # Level 2: #0284c7
    (56, 189, 248),  # Level 3: #38bdf8
    (125, 211, 252), # Level 4: #7dd3fc
]

# --- Math & Projection (ported from ContributionSkyline) ---
def clamp01(v: float) -> float:
    return 0.0 if v <= 0.0 else (1.0 if v >= 1.0 else v)

def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t

def ease_in_out_cubic(x: float) -> float:
    t = clamp01(x)
    return 4 * t * t * t if t < 0.5 else 1 - math.pow(-2 * t + 2, 3) / 2

def ease_out_cubic(x: float) -> float:
    return 1 - math.pow(1 - clamp01(x), 3)

def smoothstep(a: float, b: float, x: float) -> float:
    t = clamp01((x - a) / (b - a))
    return t * t * (3 - 2 * t)

WAVE = 0.42
YAW_3D = math.pi / 4
ELEV_3D = (34 * math.pi) / 180

def rise_at(t: float, week: int, weeks: int, day: int) -> float:
    d = (week / max(1, weeks - 1)) * 0.36 + (day / 6.0) * 0.06
    return ease_out_cubic((t - d) / (1.0 - WAVE))

def camera(e: float, d_yaw: float = 0.0, d_elev: float = 0.0):
    yaw = min((82 * math.pi) / 180, max(0.0, lerp(0.0, YAW_3D + d_yaw, e)))
    elev = lerp(math.pi / 2, min((62 * math.pi) / 180, max((18 * math.pi) / 180, ELEV_3D + d_elev)), e)
    return math.cos(yaw), math.sin(yaw), math.sin(elev), math.cos(elev)

def project(cam, x: float, y: float, z: float):
    cs, sn, se, ce = cam
    return (x * cs - y * sn, (x * sn + y * cs) * se - z * ce)

def bar_height(count: int, max_count: int, scale: float = 1.0) -> float:
    if count > 0 and max_count > 0:
        return 0.4 + math.pow(count / max_count, 0.85) * 7.2 * scale
    return 0.2

def level_of(count: int, busy: int) -> int:
    if count <= 0:
        return 0
    if busy <= 0:
        return 4
    return 1 + min(3, int((count / busy) * 4))

# --- Fetch Real GitHub Contributions ---
def fetch_contributions(username: str):
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8")

    tds = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*id="([^"]+)"[^>]*data-level="(\d)"', html)
    if not tds:
        tds = re.findall(r'id="([^"]+)"[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', html)
        tds = [(d, cid, lvl) for cid, d, lvl in tds]

    tips = dict(re.findall(r'<tool-tip[^>]*for="([^"]+)"[^>]*>(.*?)</tool-tip>', html, re.S))

    days = []
    for date_str, cid, _lvl in tds:
        tip = tips.get(cid, "")
        m = re.search(r'(\d+)\s+contribution', tip)
        count = int(m.group(1)) if m else 0
        days.append((date_str, count))

    days.sort(key=lambda x: x[0])
    return days

def build_model(days):
    cells = []
    # Align start to Sunday (0)
    first_dt = datetime.strptime(days[0][0], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    # Python weekday(): Mon=0..Sun=6 -> Sun=0..Sat=6
    first_dow = (first_dt.weekday() + 1) % 7
    for idx, (date_str, count) in enumerate(days):
        pos = idx + first_dow
        cells.append({
            "date": date_str,
            "count": count,
            "week": pos // 7,
            "day": pos % 7,
            "level": 0,
        })

    nz = sorted(c["count"] for c in cells if c["count"] > 0)
    busy = nz[int(0.95 * (len(nz) - 1))] if nz else 0
    max_count = nz[-1] if nz else 0
    for c in cells:
        c["level"] = level_of(c["count"], busy)
        c["hgt"] = bar_height(c["count"], max_count, 1.0)

    weeks = (cells[-1]["week"] + 1) if cells else 0

    # Stats
    total = sum(c["count"] for c in cells)
    best = max(cells, key=lambda c: c["count"])
    run = 0
    run_start = None
    longest = (0, None, None)
    for c in cells:
        if c["count"] > 0:
            if run == 0:
                run_start = c["date"]
            run += 1
            if run > longest[0]:
                longest = (run, run_start, c["date"])
        else:
            run = 0

    j = len(cells) - 1
    if j >= 0 and cells[j]["count"] == 0:
        j -= 1
    end_at = j
    while j >= 0 and cells[j]["count"] > 0:
        j -= 1
    cur_days = end_at - j
    current = (cur_days, cells[j + 1]["date"], cells[end_at]["date"]) if cur_days > 0 else (0, None, None)

    return {
        "cells": cells,
        "weeks": weeks,
        "max": max_count,
        "total": total,
        "busiest": best,
        "longest": longest,
        "current": current,
        "first": cells[0]["date"],
        "last": cells[-1]["date"],
    }

def fmt_date(d_str: str, with_year: bool = False) -> str:
    if not d_str:
        return "—"
    dt = datetime.strptime(d_str, "%Y-%m-%d")
    return dt.strftime("%b %d, %Y" if with_year else "%b %d").replace(" 0", " ")

# --- Fonts ---
def load_font(candidates, size):
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

SANS_BOLD = [
    "C:/Windows/Fonts/segoeuib.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
SANS_REG = [
    "C:/Windows/Fonts/segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]
MONO_REG = [
    "C:/Windows/Fonts/consola.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]
MONO_BOLD = [
    "C:/Windows/Fonts/consolab.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
]

FONT_BOLD_LG = load_font(SANS_BOLD, 16)
FONT_REG = load_font(SANS_REG, 15)
FONT_STAT_VAL = load_font(SANS_BOLD, 34)
FONT_STAT_LBL = load_font(SANS_REG, 12)
FONT_STAT_UNIT = load_font(SANS_REG, 13)
FONT_MONO_SM = load_font(MONO_REG, 11)
FONT_MONO_BOLD = load_font(MONO_BOLD, 11)

W, H = 850, 440

def draw_stat_block(draw, x, y, label, val_str, unit_str, sub_str, align="right"):
    # Clean corner HUD stat
    if align == "right":
        draw.text((x, y), label, fill=MUTED_TEXT, font=FONT_STAT_LBL, anchor="ra")
        vb = draw.textbbox((0, 0), val_str, font=FONT_STAT_VAL)
        vw = vb[2] - vb[0]
        ub = draw.textbbox((0, 0), unit_str, font=FONT_STAT_UNIT)
        uw = ub[2] - ub[0]
        sb = draw.textbbox((0, 0), sub_str, font=FONT_STAT_LBL)
        sw = sb[2] - sb[0]
        right_col_w = max(uw, sw)
        draw.text((x - right_col_w - 8, y + 16), val_str, fill=ACCENT, font=FONT_STAT_VAL, anchor="ra")
        draw.text((x - right_col_w, y + 20), unit_str, fill=FG_TEXT, font=FONT_STAT_UNIT, anchor="la")
        draw.text((x - right_col_w, y + 36), sub_str, fill=MUTED_TEXT, font=FONT_STAT_LBL, anchor="la")
    else:
        draw.text((x, y), label, fill=MUTED_TEXT, font=FONT_STAT_LBL, anchor="la")
        vb = draw.textbbox((0, 0), val_str, font=FONT_STAT_VAL)
        vw = vb[2] - vb[0]
        draw.text((x, y + 16), val_str, fill=ACCENT, font=FONT_STAT_VAL, anchor="la")
        draw.text((x + vw + 8, y + 20), unit_str, fill=FG_TEXT, font=FONT_STAT_UNIT, anchor="la")
        draw.text((x, y + 54 - 16 if False else y + 36), "", fill=MUTED_TEXT)
        draw.text((x + vw + 8, y + 36), sub_str, fill=MUTED_TEXT, font=FONT_STAT_LBL, anchor="la")

def render_frame(model, t: float, d_yaw: float = 0.0) -> Image.Image:
    # Render at 1x crisp resolution
    img = Image.new("RGB", (W, H), BG_CARD)
    draw = ImageDraw.Draw(img)

    # Outer card border
    draw.rounded_rectangle([0, 0, W - 1, H - 1], radius=10, fill=BG_CARD, outline=BORDER_COL, width=1)
    # Top accent bar
    draw.line([(10, 1), (W - 10, 1)], fill=ACCENT, width=2)

    # Header
    total_str = f"{model['total']:,}"
    draw.text((22, 18), total_str, fill=FG_TEXT, font=FONT_BOLD_LG)
    tw = draw.textbbox((0, 0), total_str, font=FONT_BOLD_LG)[2]
    draw.text((22 + tw + 6, 19), "contributions in the last year", fill=(203, 213, 225), font=FONT_REG)

    # 2D / 3D Pill Toggle indicator in top right
    e = ease_in_out_cubic(t)
    tog_x, tog_y, tog_w, tog_h = W - 86, 15, 64, 26
    draw.rounded_rectangle([tog_x, tog_y, tog_x + tog_w, tog_y + tog_h], radius=6, fill=BG_STAGE, outline=BORDER_COL, width=1)
    knob_x = lerp(tog_x + 3, tog_x + 33, e)
    draw.rounded_rectangle([knob_x, tog_y + 3, knob_x + 28, tog_y + tog_h - 3], radius=4, fill=ACCENT)
    c2d = BG_STAGE if e < 0.5 else MUTED_TEXT
    c3d = BG_STAGE if e >= 0.5 else MUTED_TEXT
    draw.text((tog_x + 17, tog_y + 13), "2D", fill=c2d, font=FONT_MONO_BOLD, anchor="mm")
    draw.text((tog_x + 47, tog_y + 13), "3D", fill=c3d, font=FONT_MONO_BOLD, anchor="mm")

    # Inner stage container
    st_x, st_y, st_w, st_h = 18, 52, W - 36, H - 70
    draw.rounded_rectangle([st_x, st_y, st_x + st_w, st_y + st_h], radius=8, fill=BG_STAGE, outline=BORDER_COL, width=1)

    # Projection area
    canvas_x, canvas_y = st_x + 12, st_y + 10
    canvas_w, canvas_h = st_w - 24, st_h - 42

    cam = camera(e, d_yaw, 0.0)
    cs, sn, se, ce = cam
    cells = model["cells"]
    weeks = model["weeks"]

    w_box = lerp(0.78, 0.90, e)
    off = (1.0 - w_box) / 2.0

    # Compute current z and extent
    zs = [rise_at(t, c["week"], weeks, c["day"]) * c["hgt"] for c in cells]
    minx = float("inf")
    maxx = float("-inf")
    miny = float("inf")
    maxy = float("-inf")
    for idx, c in enumerate(cells):
        x0 = c["week"] + off
        y0 = c["day"] + off
        z = zs[idx]
        for px0, py0, pz0 in [
            (x0, y0, z), (x0 + w_box, y0, z), (x0, y0 + w_box, z),
            (x0 + w_box, y0 + w_box, 0), (x0, y0 + w_box, 0), (x0 + w_box, y0, 0)
        ]:
            px_v, py_v = project(cam, px0, py0, pz0)
            if px_v < minx: minx = px_v
            if px_v > maxx: maxx = px_v
            if py_v < miny: miny = py_v
            if py_v > maxy: maxy = py_v

    # Include space for month labels
    for px0, py0 in [(0, 7 + 1.2 * e), (weeks, 7 + 1.2 * e)]:
        px_v, py_v = project(cam, px0, py0, 0)
        minx = min(minx, px_v); maxx = max(maxx, px_v)
        miny = min(miny, py_v); maxy = max(maxy, py_v)

    pad = lerp(12.0, 16.0, e)
    aw = canvas_w - 2 * pad
    ah = canvas_h - 2 * pad
    bw = max(1e-6, maxx - minx)
    bh = max(1e-6, maxy - miny)
    s = min(aw / bw, ah / bh)
    ox = canvas_x + pad + (aw - bw * s) / 2.0 - minx * s
    oy = canvas_y + pad + (ah - bh * s) / 2.0 - miny * s

    def proj_px(x, y, z):
        return (
            ox + (x * cs - y * sn) * s,
            oy + ((x * sn + y * cs) * se - z * ce) * s,
        )

    # Painter's sort
    order = sorted(range(len(cells)), key=lambda i: (cells[i]["week"] + 0.5) * sn + (cells[i]["day"] + 0.5) * cs)

    for i in order:
        c = cells[i]
        x0 = c["week"] + off
        y0 = c["day"] + off
        x1 = x0 + w_box
        y1 = y0 + w_box
        z = zs[i]

        p_top = [proj_px(x0, y0, z), proj_px(x1, y0, z), proj_px(x1, y1, z), proj_px(x0, y1, z)]
        tall = z * ce * s
        r, g, b = LEVEL_COLORS[c["level"]]

        # +y face (left)
        if tall > 0.35 and w_box * cs * s > 0.35:
            p_left = [proj_px(x0, y1, 0), proj_px(x1, y1, 0), p_top[2], p_top[3]]
            draw.polygon(p_left, fill=(int(r * 0.84), int(g * 0.84), int(b * 0.84)))

        # +x face (right)
        if tall > 0.35 and w_box * sn * s > 0.35:
            p_right = [proj_px(x1, y0, 0), proj_px(x1, y1, 0), p_top[2], p_top[1]]
            draw.polygon(p_right, fill=(int(r * 0.68), int(g * 0.68), int(b * 0.68)))

        # top face
        draw.polygon(p_top, fill=(r, g, b))

    # Corner Stats (fade in smoothly as e -> 1)
    stat_alpha = smoothstep(0.55, 1.0, e)
    if stat_alpha > 0.05:
        # Draw directly (since it's dark background, interpolate brightness)
        # Top Right: 1 year total & Busiest day
        draw_stat_block(
            draw, st_x + st_w - 18, st_y + 16,
            "1 year total", f"{model['total']:,}", "contributions",
            f"{fmt_date(model['first'], True)} — {fmt_date(model['last'], True)}",
            align="right"
        )
        draw_stat_block(
            draw, st_x + st_w - 18, st_y + 82,
            "Busiest day", str(model["busiest"]["count"]), "contributions",
            fmt_date(model["busiest"]["date"]),
            align="right"
        )
        # Bottom Left: Longest streak & Current streak
        draw_stat_block(
            draw, st_x + 18, st_y + st_h - 165,
            "Longest streak", str(model["longest"][0]), "days",
            f"{fmt_date(model['longest'][1])} — {fmt_date(model['longest'][2])}",
            align="left"
        )
        draw_stat_block(
            draw, st_x + 18, st_y + st_h - 99,
            "Current streak", str(model["current"][0]), "days",
            f"{fmt_date(model['current'][1])} — {fmt_date(model['current'][2])}" if model["current"][0] > 0 else "—",
            align="left"
        )

    # Bottom footer inside stage
    foot_y = st_y + st_h - 24
    draw.text((st_x + 16, foot_y), "parvlabs // live 3d contribution skyline", fill=MUTED_TEXT, font=FONT_MONO_SM)

    # Legend (Less [][][][][] More)
    leg_x = st_x + st_w - 16
    draw.text((leg_x, foot_y), "More", fill=MUTED_TEXT, font=FONT_MONO_SM, anchor="ra")
    lx = leg_x - 36
    for col in reversed(LEVEL_COLORS):
        draw.rounded_rectangle([lx - 11, foot_y + 1, lx, foot_y + 12], radius=2, fill=col)
        lx -= 15
    draw.text((lx - 4, foot_y), "Less", fill=MUTED_TEXT, font=FONT_MONO_SM, anchor="ra")

    return img

def main():
    print("Fetching real GitHub contributions for parvlabs...")
    days = fetch_contributions("parvlabs")
    model = build_model(days)
    print(f"Loaded {len(days)} days | Total: {model['total']} | Busiest: {model['busiest']['count']} ({model['busiest']['date']}) | Longest: {model['longest'][0]}d")

    tmp_dir = "temp_skyline_frames"
    if os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir)
    os.makedirs(tmp_dir)

    frames = []
    # 1. Hold 2D flat heatmap (12 frames = 0.8s)
    for _ in range(12):
        frames.append((0.0, 0.0))
    # 2. Morph 2D -> 3D skyline (24 frames = 1.6s)
    for i in range(1, 25):
        frames.append((i / 24.0, 0.0))
    # 3. Gentle 3D orbit sway + hold (45 frames = 3.0s)
    for i in range(45):
        sway = math.sin((i / 45.0) * math.pi * 2) * 0.08
        frames.append((1.0, sway))
    # 4. Morph 3D -> 2D flat heatmap (20 frames = 1.33s)
    for i in range(19, -1, -1):
        frames.append((i / 20.0, 0.0))

    print(f"Rendering {len(frames)} frames...")
    for idx, (t_val, dyaw) in enumerate(frames):
        im = render_frame(model, t_val, dyaw)
        im.save(f"{tmp_dir}/f_{idx:03d}.png")

    out_gif = "assets/contribution-skyline.gif"
    cmd = [
        "ffmpeg", "-y", "-framerate", "15", "-i", f"{tmp_dir}/f_%03d.png",
        "-vf", "split[s0][s1];[s0]palettegen=max_colors=96[p];[s1][p]paletteuse=dither=none",
        out_gif
    ]
    subprocess.run(cmd, check=True)
    shutil.rmtree(tmp_dir)
    size_kb = os.path.getsize(out_gif) / 1024
    print(f"Generated {out_gif} ({size_kb:.1f} KB)")

if __name__ == "__main__":
    main()
