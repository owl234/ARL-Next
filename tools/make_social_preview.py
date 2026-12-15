#!/usr/bin/env python3
"""Generate GitHub Social Preview (1280x640) for ARL-Next.

Usage:
    python3 tools/make_social_preview.py
Output:
    img/social-preview.png (1280x640, <1MB)

Role: uploaded once to GitHub Settings -> Social preview, served as the
og:image card when the repo URL is shared externally. Referenced by nothing
in the repo, invisible on github.com itself.

Design constraint: TIMELESS ONLY. No version number, no release-specific
claims -- the image must stay valid across releases without regeneration.
Only regenerate when brand positioning or the dashboard UI changes
materially.
Layout: dark gradient background, left text block (title/subtitle/selling
points), right dashboard screenshot with rounded corners + accent border.
Fonts: Arial Bold (EN) + Hiragino Sans GB (CN). Stdlib + Pillow only.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1280, 640
REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "img" / "dashboard.png"
DST = REPO / "img" / "social-preview.png"
FONT_EN = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
FONT_CN = "/System/Library/Fonts/Hiragino Sans GB.ttc"

BG_TOP = (15, 23, 42)
BG_BOT = (24, 34, 58)
GRID = (26, 38, 66)
ACCENT = (71, 158, 245)       # Fluent 2 dark accent blue (#479EF5)
GLOW_BLUE = (15, 108, 189)    # Fluent 2 primary blue (#0F6CBD)
TEXT_MAIN = (245, 247, 250)
TEXT_SUB = (196, 206, 226)
PILL_BG = (30, 42, 72)
TEXT_TAG = (232, 238, 248)
TEXT_DIM = (148, 162, 188)


def font(size, cn=False):
    try:
        return ImageFont.truetype(FONT_CN if cn else FONT_EN, size)
    except OSError:
        return ImageFont.load_default()


def rounded(img, radius):
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, *img.size], radius, fill=255)
    img.putalpha(mask)
    return img


def pill(d, x, y, text, fnt, fg, bg=None, outline=None, pad_left=34, pad_right=16, pad_y=9):
    bbox = d.textbbox((0, 0), text, font=fnt)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w, h = tw + pad_left + pad_right, th + pad_y * 2
    if bg is not None:
        d.rounded_rectangle([x, y, x + w, y + h], h // 2, fill=bg)
    if outline is not None:
        d.rounded_rectangle([x, y, x + w, y + h], h // 2, outline=outline, width=2)
    return w, h


def main():
    base = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(base)
    for y in range(H):  # vertical gradient
        t = y / H
        d.line([(0, y), (W, y)],
               fill=tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOT)))
    for gx in range(0, W, 48):  # faint engineering grid
        d.line([(gx, 0), (gx, H)], fill=GRID, width=1)
    for gy in range(0, H, 48):
        d.line([(0, gy), (W, gy)], fill=GRID, width=1)

    # smooth radial accent glows (RGBA blurred ellipses to avoid hard box seams)
    def add_glow(canvas, center, rx, ry, color, alpha, blur):
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        cx, cy = center
        ld.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(*color, alpha))
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
        return Image.alpha_composite(canvas.convert("RGBA"), layer).convert("RGB")

    base = add_glow(base, (90, 60), 340, 220, ACCENT, alpha=72, blur=110)
    base = add_glow(base, (1120, 560), 360, 240, GLOW_BLUE, alpha=95, blur=120)
    d = ImageDraw.Draw(base)

    left_x = 56
    f_title, f_sub, f_tag, f_badge, f_ver = font(70), font(22), font(22, cn=True), font(18), font(20)
    d.text((left_x, 66), "ARL-Next", font=f_title, fill=TEXT_MAIN)
    d.text((left_x, 154), "Modern Attack Surface Reconnaissance", font=f_sub, fill=TEXT_SUB)
    d.text((left_x, 186), "& Asset Monitoring Platform", font=f_sub, fill=TEXT_SUB)
    d.line([(left_x, 234), (left_x + 176, 234)], fill=ACCENT, width=4)

    # selling points as filled pills (readable at thumbnail size)
    tags = ["企业资产关联", "异步解耦调度", "原生 MCP 集成", "容器化开箱部署"]
    y = 256
    for tag in tags:
        w, h = pill(d, left_x, y, tag, f_tag, TEXT_TAG, bg=PILL_BG)
        d.ellipse([left_x + 14, y + h // 2 - 5, left_x + 24, y + h // 2 + 5], fill=ACCENT)
        d.text((left_x + 34, y + 7), tag, font=f_tag, fill=TEXT_TAG)
        y += h + 12

    # capability badges (timeless: no version number, see docstring)
    badges = ["Docker-Ready", "MCP-Native", "GPL-3.0"]
    bx = left_x
    by = y + 10
    for b in badges:
        w, h = pill(d, bx, by, b, f_badge, ACCENT, outline=ACCENT, pad_left=16, pad_right=16, pad_y=9)
        bbox = d.textbbox((0, 0), b, font=f_badge)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text((bx + (w - tw) // 2 - bbox[0], by + (h - th) // 2 - bbox[1]), b, font=f_badge, fill=ACCENT)
        bx += w + 10
    d.text((left_x, 572), "github.com/owl234/ARL-Next", font=f_ver, fill=TEXT_DIM)

    # screenshot card with drop shadow (full aspect-ratio fit, no edge clipping)
    shot = Image.open(SRC).convert("RGB")
    card_x = 508
    sw = W - card_x - left_x - 8  # symmetric right margin matching left_x
    sh = round(sw * shot.height / shot.width)
    card_y = (H - (sh + 8)) // 2
    resample = getattr(Image, "Resampling", Image).LANCZOS
    shot = shot.resize((sw, sh), resample)
    shot = rounded(shot, 16)
    shadow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow_layer).rounded_rectangle(
        [card_x - 2, card_y + 10, card_x + sw + 10, card_y + sh + 18],
        22,
        fill=(0, 0, 0, 130),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(24))
    base = Image.alpha_composite(base.convert("RGBA"), shadow_layer).convert("RGB")
    card = Image.new("RGBA", (sw + 8, sh + 8), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle([0, 0, sw + 8, sh + 8], 20, outline=ACCENT, width=3)
    base.paste(card, (card_x, card_y), card)
    base.paste(shot, (card_x + 4, card_y + 4), shot)

    DST.parent.mkdir(parents=True, exist_ok=True)
    DST.unlink(missing_ok=True)
    base.save(DST, optimize=True)
    kb = DST.stat().st_size // 1024
    print(f"saved {DST} {base.size} {kb}KB")
    assert DST.stat().st_size < 1024 * 1024, "must be <1MB"


if __name__ == "__main__":
    main()
