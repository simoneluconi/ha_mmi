"""Draw the MMI Bridge brand icons: a house outline with a generic car inside.

Original artwork, no third-party marks. Needs Pillow.

    python tools/make_brand_icons.py [OUTDIR]     (default: custom_components/ha_mmi/brand)

Writes icon.png (256x256), icon@2x.png (512x512) and the dark_ variants (light car for
dark themes). Home Assistant (2026.x) serves these for a custom integration from its
brand/ folder; logo.png falls back to icon.png, so no separate logo is needed.
"""

from pathlib import Path
import sys

from PIL import Image, ImageDraw

BLUE = (3, 169, 244, 255)
CAR_LIGHT_THEME = (38, 50, 56, 255)
CAR_DARK_THEME = (224, 224, 224, 255)
WHITE = (255, 255, 255, 255)


def draw(size: int, car: tuple[int, int, int, int]) -> Image.Image:
    """Render the glyph at 4x and downscale (anti-aliasing)."""
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = s / 100.0
    w = round(6 * u)
    # house: roof and walls (outline, round ends)
    roof = [(8 * u, 46 * u), (50 * u, 8 * u), (92 * u, 46 * u)]
    d.line(roof, fill=BLUE, width=w, joint="curve")
    for x, y in roof[::2]:
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=BLUE)
    d.line(
        [(18 * u, 40 * u), (18 * u, 92 * u), (82 * u, 92 * u), (82 * u, 40 * u)],
        fill=BLUE,
        width=w,
        joint="curve",
    )
    # car: body, cabin with two windows, wheels
    d.rounded_rectangle([26 * u, 62 * u, 74 * u, 78 * u], radius=4 * u, fill=car)
    d.polygon([(34 * u, 63 * u), (40 * u, 51 * u), (60 * u, 51 * u), (66 * u, 63 * u)], fill=car)
    d.polygon([(39 * u, 61 * u), (42.5 * u, 54 * u), (49 * u, 54 * u), (49 * u, 61 * u)], fill=BLUE)
    d.polygon([(51 * u, 61 * u), (51 * u, 54 * u), (57.5 * u, 54 * u), (61 * u, 61 * u)], fill=BLUE)
    for cx in (36, 64):
        d.ellipse([(cx - 6) * u, 72 * u, (cx + 6) * u, 84 * u], fill=car)
        d.ellipse([(cx - 2.5) * u, 75.5 * u, (cx + 2.5) * u, 80.5 * u], fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "custom_components/ha_mmi/brand"
    out.mkdir(parents=True, exist_ok=True)
    for prefix, car in (("", CAR_LIGHT_THEME), ("dark_", CAR_DARK_THEME)):
        for name, size in (("icon.png", 256), ("icon@2x.png", 512)):
            draw(size, car).save(out / f"{prefix}{name}", optimize=True)
            print("wrote", out / f"{prefix}{name}")


if __name__ == "__main__":
    main()
