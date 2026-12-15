#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assets/cyber_symbol.gif(NH농협 심볼)로 파비콘·앱 아이콘을 만든다.

원본 GIF 는 800x998 세로로 긴 투명 배경 그림이라 그대로 파비콘으로 쓰면
탭에서 노란 심볼이 흐려진다. 그래서 농협 초록(#11A84E) 정사각 타일 위에
심볼을 비율 그대로 가운데 놓아 16px 에서도 또렷하게 만든다.

    python3 scripts/make_icons.py
"""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "cyber_symbol.gif")
GREEN = (17, 168, 78, 255)
MARGIN = 0.05          # 타일 대비 여백
RADIUS = 0.22          # 모서리 둥글기 (apple-touch-icon 은 iOS 마스크용이라 0)


def tile(size: int, radius: float = RADIUS) -> Image.Image:
    """정사각 타일 하나를 만든다 (4배 슈퍼샘플링 후 축소)."""
    S = 1024
    src = Image.open(SRC).convert("RGBA")
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * radius), fill=GREEN)

    inner = int(S * (1 - 2 * MARGIN))
    w, h = src.size
    k = min(inner / w, inner / h)
    nw, nh = max(1, int(w * k)), max(1, int(h * k))
    img.alpha_composite(src.resize((nw, nh), Image.LANCZOS),
                        ((S - nw) // 2, (S - nh) // 2))
    return img.resize((size, size), Image.LANCZOS)


def gif_icon(size: int) -> Image.Image:
    """favicon.gif 용. GIF 는 1비트 투명도라 둥근 모서리가 거칠어져 꽉 찬 사각형으로 만든다."""
    return solid(size).convert("RGB").convert("P", palette=Image.ADAPTIVE, colors=64)


def solid(size: int) -> Image.Image:
    """iOS 홈화면 아이콘: 투명 모서리가 검게 보이지 않도록 꽉 찬 사각형."""
    return tile(size, radius=0.0)


def main() -> None:
    tile(512).save(os.path.join(ROOT, "icon-512.png"))
    tile(192).save(os.path.join(ROOT, "icon-192.png"))
    tile(48).save(os.path.join(ROOT, "favicon-48x48.png"))
    tile(32).save(os.path.join(ROOT, "favicon-32x32.png"))
    tile(16).save(os.path.join(ROOT, "favicon-16x16.png"))
    solid(180).convert("RGB").save(os.path.join(ROOT, "apple-touch-icon.png"))

    # favicon.ico: 여러 크기를 한 파일에
    ico = tile(64)
    ico.save(os.path.join(ROOT, "favicon.ico"),
             sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])

    # favicon.gif: <link rel="icon" type="image/gif"> 용 (투명 배경 유지)
    gif = gif_icon(64)
    gif.save(os.path.join(ROOT, "favicon.gif"), save_all=False)
    print("icons written from", os.path.relpath(SRC, ROOT))


if __name__ == "__main__":
    main()
