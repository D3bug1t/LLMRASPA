"""Draw the LLM-RASPA app icon (same design as web/static/icon.svg) as a multi-size Windows .ico."""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).with_name("llmraspa.ico")
S = 512  # draw large, then downsample for smooth edges


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # vertical-diagonal gradient background in a rounded square
    grad = Image.new("RGBA", (S, S))
    top, bottom = (0x2B, 0x88, 0xD8), (0x00, 0x50, 0xA0)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S)
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([16, 16, S - 16, S - 16], radius=112, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    k = S / 64
    hexagon = [(32, 10), (51, 21), (51, 43), (32, 54), (13, 43), (13, 21)]
    pts = [(x * k, y * k) for x, y in hexagon]
    d.line(pts + [pts[0]], fill=(255, 255, 255, 235), width=int(3.5 * k), joint="curve")
    for x, y in pts:
        r = 4 * k
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 255))
    d.line([(22 * k, 32 * k), (42 * k, 32 * k)], fill=(0xFF, 0xD3, 0x6B, 255), width=int(3 * k))
    for cx, r, color in ((22, 5, (0xFF, 0x8A, 0x5C)), (42, 5, (0xFF, 0x8A, 0x5C)), (32, 4.2, (0xFF, 0xD3, 0x6B))):
        d.ellipse([(cx - r) * k, (32 - r) * k, (cx + r) * k, (32 + r) * k], fill=color + (255,))
    return img


if __name__ == "__main__":
    big = draw()
    big.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.resize((256, 256), Image.LANCZOS).save(OUT.with_suffix(".png"))
    print(f"wrote {OUT}")
