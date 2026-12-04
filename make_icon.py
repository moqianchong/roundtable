"""生成圆桌的图标（3F-1「纯白刀削」）：曜石黑圆角底板上，纯白实心圆台居中，
外面两阶各四段的白色圆环，段与段之间是刀削直切的径向缺口；内环缺口在上下左右，
外环缺口在四个斜角，两阶错开。圆台、内环、外环之间按等距留出间隙。只用标准库。
输出 static/icon.ico（桌面快捷方式、托盘、任务栏用）和 static/icon.png（网页标签用）。"""
import math
import os
import struct
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
PLATE = (0x18, 0x18, 0x1B)           # 曜石黑
WHITE = (0xFF, 0xFF, 0xFF)
CORNER = 0.22                        # 底板圆角半径（相对边长）
HUB = 0.118                          # 中心圆台半径
GAP = 0.045                          # 圆台、内环、外环之间的等距间隙
BAND = 0.088                         # 每一阶圆环的宽度
INNER = (HUB + GAP, HUB + GAP + BAND)
OUTER = (INNER[1] + GAP, INNER[1] + GAP + BAND)
INNER_CUT = 13                       # 内环缺口半角（度），径向直切
OUTER_CUT = 16                       # 外环缺口半角（度）
SS = 4                               # 每个像素 4×4 采样，边缘平滑


def shade(fx, fy):
    """单位坐标 (0..1) 上的颜色，底板外返回 None。"""
    m = CORNER
    cx, cy = min(max(fx, m), 1 - m), min(max(fy, m), 1 - m)
    if (fx - cx) ** 2 + (fy - cy) ** 2 > m * m:
        return None
    x, y = fx - 0.5, fy - 0.5
    d = math.hypot(x, y)
    if d <= HUB:
        return WHITE
    a = math.degrees(math.atan2(y, x)) % 90   # 0..90，0 和 90 是上下左右
    if INNER[0] <= d <= INNER[1]:
        # 缺口在上下左右
        if INNER_CUT < a < 90 - INNER_CUT:
            return WHITE
    if OUTER[0] <= d <= OUTER[1]:
        # 缺口在四个斜角
        if abs(a - 45) > OUTER_CUT:
            return WHITE
    return PLATE


def render(n):
    px = bytearray(n * n * 4)
    for y in range(n):
        for x in range(n):
            r = g = b = a = 0
            for sy in range(SS):
                for sx in range(SS):
                    c = shade((x + (sx + 0.5) / SS) / n, (y + (sy + 0.5) / SS) / n)
                    if c:
                        r += c[0]; g += c[1]; b += c[2]; a += 1
            i = (y * n + x) * 4
            if a:
                px[i:i + 4] = bytes((r // a, g // a, b // a, 255 * a // (SS * SS)))
    return bytes(px)


def png(n):
    data = render(n)
    raw = b"".join(b"\x00" + data[y * n * 4:(y + 1) * n * 4] for y in range(n))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(sizes=(16, 24, 32, 48, 64, 256)):
    images = [png(n) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for n, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + entries + b"".join(images)


if __name__ == "__main__":
    with open(os.path.join(ROOT, "static", "icon.ico"), "wb") as f:
        f.write(ico())
    with open(os.path.join(ROOT, "static", "icon.png"), "wb") as f:
        f.write(png(64))
    print("ok")
