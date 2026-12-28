"""生成 icon.ico（开发期工具，运行时不依赖 Pillow）。

图标含义：两台显示器，左边空心、右边实心高亮 —— 窗口被送到副屏。
16/20 只有两块矩形，24/32 带支架，40+ 用 1024 超采样稿缩放。

用法：python tools/make_icon.py
输出：icon.ico（多尺寸）、tools/icon-preview.png（目视检查用）
"""

from PIL import Image, ImageDraw

OUT_ICO = "icon.ico"
OUT_PREVIEW = "tools/icon-preview.png"

# 底板：带底色（像 App 图标）还是透明（更像系统托盘图标）
BACKDROP = True
# light = 亮底板 + 深色双屏（深色任务栏上最醒目）；dark = 深底板 + 亮色双屏
STYLE = "light"

DARK_A = (30, 21, 51)      # #1E1533
DARK_B = (17, 13, 30)      # #110D1E
PURPLE = (139, 92, 246)    # #8B5CF6
CYAN = (125, 211, 252)     # #7DD3FC
LEFT_STROKE = (150, 133, 220)
INK = (24, 18, 42)         # 亮底板上的深色图形
LIGHT = STYLE == "light"


def vgrad(size, c1, c2):
    w, h = size
    strip = Image.new("RGB", (1, h))
    px = strip.load()
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = tuple(round(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return strip.resize(size, Image.BILINEAR)


def paste_rounded(base, box, radius, fill_img=None, fill=None):
    w, h = box[2] - box[0], box[3] - box[1]
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    if fill_img is not None:
        base.paste(fill_img.resize((w, h), Image.LANCZOS), box[:2], mask)
    else:
        base.paste(Image.new("RGBA", (w, h), fill), box[:2], mask)


def draw_large(n=1024):
    """大尺寸稿：两台横版显示器，左空心、右实心高亮。"""
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    k = n / 512.0
    def s(v):
        return round(v * k)

    if BACKDROP:
        if LIGHT:
            plate = vgrad((n, n), (167, 139, 250), (56, 189, 248)).convert("RGBA")
            ring = (255, 255, 255, 70)
        else:
            plate = vgrad((n, n), DARK_A, DARK_B).convert("RGBA")
            ring = (139, 92, 246, 70)
        paste_rounded(img, (s(16), s(16), n - s(16), n - s(16)), s(112), fill_img=plate)
        ImageDraw.Draw(img).rounded_rectangle(
            (s(16), s(16), n - s(16), n - s(16)), radius=s(112),
            outline=ring, width=s(3))

    d = ImageDraw.Draw(img)
    c_left = INK + (255,) if LIGHT else LEFT_STROKE
    c_line = INK + (110,) if LIGHT else (150, 133, 220, 120)
    c_stand = INK + (235,) if LIGHT else (150, 133, 220, 190)

    # 左显示器：空心框 + 支架
    d.rounded_rectangle((s(74), s(168), s(224), s(296)), radius=s(12),
                        outline=c_left, width=s(13))
    d.line((s(92), s(210), s(206), s(210)), fill=c_line, width=s(8))
    d.rectangle((s(141), s(296), s(157), s(310)), fill=c_stand)
    d.rounded_rectangle((s(112), s(310), s(186), s(322)), radius=s(6), fill=c_stand)

    # 右显示器：实心 + 高光条 + 支架
    if LIGHT:
        paste_rounded(img, (s(288), s(168), s(438), s(296)), s(12), fill=INK + (255,))
    else:
        glow = vgrad((s(150), s(128)), PURPLE, CYAN).convert("RGBA")
        paste_rounded(img, (s(288), s(168), s(438), s(296)), s(12), fill_img=glow)
    d = ImageDraw.Draw(img)
    d.line((s(306), s(210), s(420), s(210)), fill=(255, 255, 255, 235), width=s(9))
    d.line((s(306), s(238), s(372), s(238)), fill=(255, 255, 255, 130), width=s(7))
    c_stand_r = INK + (235,) if LIGHT else (125, 211, 252, 210)
    d.rectangle((s(355), s(296), s(371), s(310)), fill=c_stand_r)
    d.rounded_rectangle((s(326), s(310), s(400), s(322)), radius=s(6), fill=c_stand_r)
    return img


def draw_small(size):
    """16/20 专用：只有两块矩形，任何细节都会糊。颜色特意提亮 ——
    16px 在深色任务栏上再叠深紫就看不出来了。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if BACKDROP:
        d.rectangle((0, 0, size - 1, size - 1),
                    fill=(139, 92, 246, 255) if LIGHT else DARK_A + (255,))
    top = max(3, size // 3)
    bot = size - top - 1
    stroke = INK + (255,) if LIGHT else (206, 189, 255)
    solid = INK + (255,) if LIGHT else (167, 139, 250, 255)
    d.rectangle((1, top, size // 2 - 1, bot), outline=stroke, width=1)
    d.rectangle((size // 2 + 1, top, size - 2, bot), fill=solid)
    return img


def draw_mid(size, stand=True):
    """24/32 专用：整数像素对齐，避免缩放糊边。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if BACKDROP:
        r = max(4, size // 7)
        if LIGHT:
            plate = vgrad((size, size), (167, 139, 250), (56, 189, 248)).convert("RGBA")
            paste_rounded(img, (0, 0, size - 1, size - 1), r, fill_img=plate)
        else:
            d.rounded_rectangle((0, 0, size - 1, size - 1), radius=r, fill=DARK_A + (255,))

    m = max(2, round(size * 0.09))
    gap = max(2, round(size * 0.10))
    sw = (size - 2 * m - gap) // 2
    top = round(size * 0.26)
    bot = round(size * (0.58 if stand else 0.68))
    lw = max(2, round(size * 0.06))
    lx0, lx1 = m, m + sw
    rx0, rx1 = m + sw + gap, size - m

    c_left = INK + (255,) if LIGHT else LEFT_STROKE
    d.rounded_rectangle((lx0, top, lx1, bot), radius=1, outline=c_left, width=lw)
    if LIGHT:
        paste_rounded(img, (rx0, top, rx1, bot), 1, fill=INK + (255,))
    else:
        glow = vgrad((rx1 - rx0 + 1, bot - top + 1), PURPLE, CYAN).convert("RGBA")
        paste_rounded(img, (rx0, top, rx1, bot), 1, fill_img=glow)

    if stand:
        neck = max(2, round(size * 0.05))
        nh = max(1, round(size * 0.07))
        bw = max(4, round(size * 0.22))
        bh = max(1, round(size * 0.04))
        for cx in ((lx0 + lx1) // 2, (rx0 + rx1) // 2):
            col = INK + (235,) if LIGHT else ((150, 133, 220, 200) if cx < size // 2
                                              else (125, 211, 252, 210))
            d.rectangle((cx - neck // 2, bot, cx + neck // 2, bot + nh), fill=col)
            d.rectangle((cx - bw // 2, bot + nh, cx + bw // 2, bot + nh + bh), fill=col)
    return img


def main():
    big = draw_large(1024)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = {}
    for sz in sizes:
        if sz <= 20:
            frames[sz] = draw_small(sz)
        elif sz <= 32:
            frames[sz] = draw_mid(sz, stand=(sz >= 32))
        else:
            frames[sz] = big.resize((sz, sz), Image.LANCZOS)

    frames[256].save(OUT_ICO, format="ICO", sizes=[(s, s) for s in sizes],
                     append_images=[frames[s] for s in sizes if s != 256])

    pad, gap = 16, 14
    row_h = 128
    cols = sizes[:7]
    shown = [(c, c * 3 if c <= 32 else c) for c in cols]
    W = pad * 2 + sum(w for _, w in shown) + gap * (len(shown) - 1)
    prev = Image.new("RGB", (W, row_h * 2 + pad * 2 + gap), (24, 24, 30))
    for row, bgc in enumerate([(24, 24, 30), (238, 238, 244)]):
        y0 = pad + row * (row_h + gap)
        ImageDraw.Draw(prev).rectangle((0, y0 - gap // 2, W, y0 + row_h), fill=bgc)
        x = pad
        for c, disp in shown:
            f = frames[c].resize((disp, disp), Image.NEAREST) if disp != c else frames[c]
            prev.paste(f, (x, y0 + (row_h - disp) // 2), f)
            x += disp + gap
    prev.save(OUT_PREVIEW)
    print("wrote", OUT_ICO, "and", OUT_PREVIEW, "backdrop=", BACKDROP)


if __name__ == "__main__":
    main()
