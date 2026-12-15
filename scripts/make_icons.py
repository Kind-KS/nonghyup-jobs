#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""favicon.svg 디자인을 PNG/ICO 로 렌더한다 (Pillow)."""
import os
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLUE = (49, 130, 246, 255)
WHITE = (255, 255, 255, 255)


def draw(size: int) -> Image.Image:
    S = 4  # 슈퍼샘플링
    n = size * S
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    k = n / 64.0
    d.rounded_rectangle([0, 0, n - 1, n - 1], radius=15 * k, fill=BLUE)

    # 오름차순 막대 3개 (작은 크기에서도 또렷하게)
    bars = [(14.0, 33.0, 14.0, 0.58), (27.5, 25.0, 22.0, 0.8), (41.0, 17.0, 30.0, 1.0)]
    for x, y, h, alpha in bars:
        fill = (255, 255, 255, int(255 * alpha))
        d.rounded_rectangle([x * k, y * k, (x + 9) * k, (y + h) * k],
                            radius=4.5 * k, fill=fill)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    draw(512).save(os.path.join(ROOT, "icon-512.png"))
    draw(192).save(os.path.join(ROOT, "icon-192.png"))
    draw(180).save(os.path.join(ROOT, "apple-touch-icon.png"))
    draw(32).save(os.path.join(ROOT, "favicon-32x32.png"))
    draw(16).save(os.path.join(ROOT, "favicon-16x16.png"))
    draw(64).save(os.path.join(ROOT, "favicon.ico"), sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    print("icons written")


if __name__ == "__main__":
    main()
