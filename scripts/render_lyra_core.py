"""Offline 3D machined titanium & champagne LYRA core renderer.

Separates rotating brushed-metal structural layers (outer calibration bezel, middle twisted
gymbal arcs, inner milled iris ring) from a stationary directional studio specular sheen mask
(`core_studio_light.webp`), producing realistic fixed-light metallic reflections as rings rotate
using pure CSS transforms with zero continuous Three.js GPU burn.
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


OUT_DIR = Path(__file__).resolve().parent.parent / "web" / "assets" / "core"
ECO_DIR = OUT_DIR / "eco"
S = 1440  # 2x supersampling -> 720x720 High/Balanced & 360x360 Eco
CX = CY = S // 2


def _render_machined_ring(
    size: int,
    r_inner: float,
    r_outer: float,
    base_rgb: tuple[int, int, int],
    highlight_rgb: tuple[int, int, int],
    grooves: int = 0,
    segments: int = 0,
    ticks: int = 0,
    chamfer_champagne: bool = False,
) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cx = cy = size // 2
    r_mid = 0.5 * (r_inner + r_outer)
    half_w = 0.5 * (r_outer - r_inner)
    r_max_sq = (r_outer + 3) ** 2
    r_min_sq = max(0.0, r_inner - 3) ** 2

    px = canvas.load()
    y0, y1 = max(0, int(cy - r_outer - 4)), min(size, int(cy + r_outer + 5))
    x0, x1 = max(0, int(cx - r_outer - 4)), min(size, int(cx + r_outer + 5))

    br, bg, bb = base_rgb
    hr, hg, hb = highlight_rgb

    for y in range(y0, y1):
        dy = y - cy
        dy2 = dy * dy
        for x in range(x0, x1):
            dx = x - cx
            d2 = dx * dx + dy2
            if d2 > r_max_sq or d2 < r_min_sq:
                continue
            r = math.sqrt(d2)
            alpha = 1.0
            if r > r_outer:
                alpha = max(0.0, 1.0 - (r - r_outer) / 2.4)
            elif r < r_inner:
                alpha = max(0.0, 1.0 - (r_inner - r) / 2.4)
            if alpha <= 0.0:
                continue

            u = max(-0.995, min(0.995, (r - r_mid) / max(1.0, half_w)))
            nz = math.sqrt(max(0.0, 1.0 - u * u))
            ang = math.atan2(dy, dx)

            # Azimuthally consistent brushed anodized metal profile + helical milled facets
            grain = 0.90 + 0.10 * math.sin(r * 1.4)
            relief = 1.0
            if grooves:
                relief = 0.78 + 0.28 * math.sin(ang * grooves + u * 2.6)
            if segments:
                gap = abs(math.sin(ang * segments * 0.5))
                if gap < 0.055:
                    alpha *= gap / 0.055

            # Symmetrical studio overhead crown highlight (looks consistent under any CSS rotation)
            crown = (nz ** 2.6) * relief * grain
            chamfer = 1.0 if abs(u) > 0.85 else 0.0

            c_r = min(255, int(br * (0.45 + 0.65 * crown) + hr * (crown * 0.52) + chamfer * (hr * (0.28 if chamfer_champagne else 0.14))))
            c_g = min(255, int(bg * (0.45 + 0.65 * crown) + hg * (crown * 0.52) + chamfer * (hg * (0.26 if chamfer_champagne else 0.14))))
            c_b = min(255, int(bb * (0.45 + 0.65 * crown) + hb * (crown * 0.52) + chamfer * (hb * (0.18 if chamfer_champagne else 0.16))))
            px[x, y] = (c_r, c_g, c_b, int(alpha * 255))

    if ticks > 0:
        draw = ImageDraw.Draw(canvas)
        for i in range(ticks):
            a = (i / ticks) * math.tau
            is_major = i % 5 == 0
            r0 = r_outer + 8
            r1 = r_outer + (34 if is_major else 20)
            col = (203, 179, 138, 225) if is_major else (160, 166, 178, 120)
            draw.line((cx + math.cos(a) * r0, cy + math.sin(a) * r0, cx + math.cos(a) * r1, cy + math.sin(a) * r1), fill=col, width=(4 if is_major else 2))

    return canvas


def _render_studio_light_overlay(size: int) -> Image.Image:
    """Stationary directional top-left warm pearl & bottom-right champagne rim glint."""
    ov = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = ov.load()
    cx = cy = size // 2
    r_lo2, r_hi2 = 270**2, 560**2
    for y in range(int(cy - 565), int(cy + 565)):
        dy = y - cy
        dy2 = dy * dy
        for x in range(int(cx - 565), int(cx + 565)):
            dx = x - cx
            d2 = dx * dx + dy2
            if d2 < r_lo2 or d2 > r_hi2:
                continue
            r = math.sqrt(d2)
            # Soft directional studio sweep along diagonal
            diag = -(dx + dy) / (r * 1.414)  # +1 top-left, -1 bottom-right
            top_left_shine = max(0.0, diag) ** 3.2
            bot_right_champagne = max(0.0, -diag) ** 2.6
            a = min(135, int(top_left_shine * 115 + bot_right_champagne * 95))
            if a <= 1:
                continue
            # Pearl top-left, champagne bottom-right
            cr = min(255, int(244 * top_left_shine + 210 * bot_right_champagne))
            cg = min(255, int(240 * top_left_shine + 182 * bot_right_champagne))
            cb = min(255, int(236 * top_left_shine + 135 * bot_right_champagne))
            px[x, y] = (cr, cg, cb, a)
    return ov.filter(ImageFilter.GaussianBlur(radius=14))


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ECO_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Outer Obsidian Calibration Ring + Engraved Champagne Ticks
    outer = _render_machined_ring(
        S, r_inner=496, r_outer=540,
        base_rgb=(24, 26, 33), highlight_rgb=(195, 198, 206),
        grooves=0, ticks=60, chamfer_champagne=True,
    )
    draw_o = ImageDraw.Draw(outer)
    draw_o.arc([CX - 480, CY - 480, CX + 480, CY + 480], start=210, end=330, fill=(203, 179, 138, 155), width=4)
    draw_o.arc([CX - 480, CY - 480, CX + 480, CY + 480], start=30, end=150, fill=(160, 166, 178, 115), width=3)

    # 2. Middle Sculpted Gunmetal Turbine & Architectural Arcs
    mid_ring = _render_machined_ring(
        S, r_inner=390, r_outer=444,
        base_rgb=(32, 34, 42), highlight_rgb=(218, 210, 194),
        grooves=6, segments=6, chamfer_champagne=True,
    )

    # 3. Inner Liquid-Titanium Reflective Iris Ring framing LYRA Typography
    inner_ring = _render_machined_ring(
        S, r_inner=296, r_outer=336,
        base_rgb=(42, 44, 54), highlight_rgb=(245, 240, 232),
        grooves=3, ticks=0, chamfer_champagne=True,
    )

    # 4. Stationary Directional Studio Lighting Overlay
    studio = _render_studio_light_overlay(S)

    layers = {
        "core_outer": outer,
        "core_mid": mid_ring,
        "core_inner": inner_ring,
        "core_studio_light": studio,
    }
    for name, img in layers.items():
        img.resize((720, 720), Image.Resampling.LANCZOS).save(OUT_DIR / f"{name}.webp", "WEBP", quality=92, method=6)
        img.resize((360, 360), Image.Resampling.LANCZOS).save(ECO_DIR / f"{name}.webp", "WEBP", quality=80, method=6)
        print(f"Saved {name}: hi={(OUT_DIR / f'{name}.webp').stat().st_size}B eco={(ECO_DIR / f'{name}.webp').stat().st_size}B")

    comp = Image.new("RGBA", (720, 720), (6, 6, 8, 255))
    for name in ("core_outer", "core_mid", "core_inner", "core_studio_light"):
        comp = Image.alpha_composite(comp, Image.open(OUT_DIR / f"{name}.webp").convert("RGBA"))
    comp.convert("RGB").save(OUT_DIR / "preview_composite.webp", "WEBP", quality=92)
    print("Composite saved cleanly.")


if __name__ == "__main__":
    main()
