"""Gera os ícones PNG da PWA (Android, iPhone, favicon). Uso: python tools/make_icons.py"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"
INK = (17, 19, 24, 255)
ACCENT = (245, 183, 0, 255)


def draw_icon(size: int, maskable: bool = False, rounded: bool = True) -> Image.Image:
    scale = 4  # desenhar maior e reduzir para suavizar
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if maskable or not rounded:
        d.rectangle([0, 0, s, s], fill=INK)
    else:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=INK)
    k = 0.78 if maskable else 1.0  # zona segura dos ícones "maskable"
    cx, cy = s / 2, s * (0.5 if maskable else 0.44)
    r = s * 0.27 * k
    w = int(s * 0.05 * k)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=ACCENT, width=w)
    hole = s * 0.066 * k
    off = s * 0.152 * k
    for dx, dy in ((0, -off), (0, off), (-off, 0), (off, 0)):
        d.ellipse([cx + dx - hole, cy + dy - hole, cx + dx + hole, cy + dy + hole], fill=ACCENT)
    c = s * 0.043 * k
    d.ellipse([cx - c, cy - c, cx + c, cy + c], fill=ACCENT)
    if not maskable:
        y = s * 0.78
        d.rectangle([0 if not rounded else s * 0.0, y, s, y + s * 0.05], fill=ACCENT)
        if rounded:  # recorta a faixa aos cantos arredondados
            mask = Image.new("L", (s, s), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=255)
            img.putalpha(Image.composite(img.getchannel("A"), Image.new("L", (s, s), 0), mask))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draw_icon(192).save(OUT / "icon-192.png")
    draw_icon(512).save(OUT / "icon-512.png")
    draw_icon(512, maskable=True).save(OUT / "maskable-512.png")
    # iOS aplica os próprios cantos: imagem quadrada, sem transparência
    draw_icon(180, rounded=False).convert("RGB").save(OUT / "apple-touch-icon.png")
    draw_icon(48).save(OUT / "favicon-48.png")
    print("Ícones gerados em", OUT)


if __name__ == "__main__":
    main()
