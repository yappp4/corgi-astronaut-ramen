# SPDX-License-Identifier: MIT
"""Corgi Astronaut Slurping Ramen in Zero Gravity.

A deterministic, standard-library-only picture program.  It paints the
scene with a small scanline rasteriser at twice the final resolution,
box-downsamples it for smooth edges, and writes one PNG image.
"""

import math
import os
import struct
import zlib

OUT_W = 1024
OUT_H = 1024
SS = 2                      # supersampling factor
W = OUT_W * SS
H = OUT_H * SS


def C(hexcode):
    """'#rrggbb' -> (r, g, b)."""
    h = hexcode.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# Palette -----------------------------------------------------------------
INK = C("#23203a")          # warm navy outline
WALL_TOP = C("#2e5f73")
WALL_BOT = C("#17384a")
PANEL = C("#3d748c")
PANEL_DK = C("#26505f")
METAL = C("#b9c9d4")
METAL_DK = C("#71879a")
SPACE = C("#0b1030")
SPACE2 = C("#1b2456")
EARTH = C("#2f7fe0")
EARTH_LT = C("#63b3f2")
LAND = C("#43b581")
LAND2 = C("#7cc46a")
CLOUD = C("#ffffff")
ORANGE = C("#e8893a")
ORANGE_DK = C("#c96a24")
CREAM = C("#fff3df")
WHITE = C("#ffffff")
SUIT = C("#f4f6f8")
SUIT_SH = C("#c9d6e2")
PINK = C("#f6a8b8")
BLUSH = C("#f49a8a")
RED = C("#d8433c")
RED_DK = C("#a82c2c")
NOODLE = C("#ffd873")
NOODLE_DK = C("#eda93c")
BROTH = C("#f2a541")
TEAL = C("#2bb3a3")
YELLOW = C("#ffc94d")
GLASS = C("#bfe6ff")


class Canvas:
    def __init__(self):
        self.buf = bytearray(W * H * 3)

    # -- low level spans --------------------------------------------------
    def span(self, y, x1, x2, color):
        if y < 0 or y >= H:
            return
        x1 = max(0, int(x1))
        x2 = min(W, int(x2))
        if x2 <= x1:
            return
        a = (y * W + x1) * 3
        self.buf[a:a + (x2 - x1) * 3] = bytes(color) * (x2 - x1)

    def blend_span(self, y, x1, x2, color, alpha):
        if y < 0 or y >= H:
            return
        x1 = max(0, int(x1))
        x2 = min(W, int(x2))
        buf = self.buf
        ia = 1.0 - alpha
        for x in range(x1, x2):
            a = (y * W + x) * 3
            buf[a] = int(buf[a] * ia + color[0] * alpha)
            buf[a + 1] = int(buf[a + 1] * ia + color[1] * alpha)
            buf[a + 2] = int(buf[a + 2] * ia + color[2] * alpha)

    # -- shapes (coordinates in final-image units) ------------------------
    def rect(self, x, y, w, h, color):
        for yy in range(int(y * SS), int((y + h) * SS)):
            self.span(yy, x * SS, (x + w) * SS, color)

    def ellipse(self, cx, cy, rx, ry, color, clip=None, alpha=None):
        y1 = int((cy - ry) * SS)
        y2 = int((cy + ry) * SS)
        for yy in range(y1, y2 + 1):
            fy = (yy / SS - cy) / ry
            if abs(fy) >= 1.0:
                continue
            dx = rx * math.sqrt(1.0 - fy * fy)
            xa, xb = (cx - dx) * SS, (cx + dx) * SS
            if clip is not None:
                ccx, ccy, cr = clip
                cyy = yy / SS
                ddy = cyy - ccy
                if abs(ddy) >= cr:
                    continue
                cdx = math.sqrt(cr * cr - ddy * ddy)
                xa = max(xa, (ccx - cdx) * SS)
                xb = min(xb, (ccx + cdx) * SS)
            if alpha is None:
                self.span(yy, xa, xb, color)
            else:
                self.blend_span(yy, xa, xb, color, alpha)

    def circle(self, cx, cy, r, color, clip=None, alpha=None):
        self.ellipse(cx, cy, r, r, color, clip=clip, alpha=alpha)

    def ring(self, cx, cy, r, width, color, alpha=None):
        """Circle outline: outer disc minus inner disc, row by row."""
        ro = r + width / 2.0
        ri = max(0.0, r - width / 2.0)
        for yy in range(int((cy - ro) * SS), int((cy + ro) * SS) + 1):
            fy = yy / SS - cy
            if abs(fy) >= ro:
                continue
            dxo = math.sqrt(ro * ro - fy * fy)
            if abs(fy) < ri:
                dxi = math.sqrt(ri * ri - fy * fy)
                spans = ((cx - dxo, cx - dxi), (cx + dxi, cx + dxo))
            else:
                spans = ((cx - dxo, cx + dxo),)
            for xa, xb in spans:
                if alpha is None:
                    self.span(yy, xa * SS, xb * SS, color)
                else:
                    self.blend_span(yy, xa * SS, xb * SS, color, alpha)

    def polygon(self, pts, color, alpha=None):
        ys = [p[1] for p in pts]
        y1, y2 = int(min(ys) * SS), int(max(ys) * SS)
        n = len(pts)
        for yy in range(y1, y2 + 1):
            fy = yy / SS
            xs = []
            for i in range(n):
                x1, y1p = pts[i]
                x2, y2p = pts[(i + 1) % n]
                if (y1p <= fy < y2p) or (y2p <= fy < y1p):
                    xs.append(x1 + (fy - y1p) * (x2 - x1) / (y2p - y1p))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                if alpha is None:
                    self.span(yy, xs[i] * SS, xs[i + 1] * SS, color)
                else:
                    self.blend_span(yy, xs[i] * SS, xs[i + 1] * SS,
                                    color, alpha)

    def line(self, x1, y1, x2, y2, width, color, alpha=None):
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * width / 2.0, dx / length * width / 2.0
        self.polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                      (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)],
                     color, alpha=alpha)
        self.circle(x1, y1, width / 2.0, color, alpha=alpha)
        self.circle(x2, y2, width / 2.0, color, alpha=alpha)

    def curve(self, pts, width, color, alpha=None):
        """Smooth polyline through pts (Catmull-Rom), round joints."""
        if len(pts) < 3:
            for i in range(len(pts) - 1):
                self.line(pts[i][0], pts[i][1], pts[i + 1][0],
                          pts[i + 1][1], width, color, alpha=alpha)
            return
        ext = [pts[0]] + list(pts) + [pts[-1]]
        samples = []
        for i in range(len(ext) - 3):
            p0, p1, p2, p3 = ext[i:i + 4]
            steps = 14
            for s in range(steps):
                t = s / steps
                t2, t3 = t * t, t * t * t
                x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t +
                           (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
                           (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
                y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t +
                           (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
                           (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
                samples.append((x, y))
        samples.append(pts[-1])
        for i in range(len(samples) - 1):
            self.line(samples[i][0], samples[i][1], samples[i + 1][0],
                      samples[i + 1][1], width, color, alpha=alpha)

    def rounded_rect(self, x, y, w, h, r, color, alpha=None):
        self.rect(x + r, y, w - 2 * r, h, color) if alpha is None else None
        if alpha is not None:
            for yy in range(int(y * SS), int((y + h) * SS)):
                self.blend_span(yy, (x + r) * SS, (x + w - r) * SS,
                                color, alpha)
        self.rect(x, y + r, w, h - 2 * r, color) if alpha is None else None
        if alpha is not None:
            for yy in range(int((y + r) * SS), int((y + h - r) * SS)):
                self.blend_span(yy, x * SS, (x + w) * SS, color, alpha)
        for cx, cy in ((x + r, y + r), (x + w - r, y + r),
                       (x + r, y + h - r), (x + w - r, y + h - r)):
            self.circle(cx, cy, r, color, alpha=alpha)

    def outlined_ellipse(self, cx, cy, rx, ry, fill, width=7, line=INK):
        self.ellipse(cx, cy, rx + width / 2, ry + width / 2, line)
        self.ellipse(cx, cy, rx - width / 2, ry - width / 2, fill)

    def outlined_polygon(self, pts, fill, width=7, line=INK):
        self.polygon(pts, fill)
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            self.line(a[0], a[1], b[0], b[1], width, line)


# Tiny 5x7 bitmap font for the few words the picture carries --------------
FONT = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "G": [".####", "#....", "#....", "#.###", "#...#", "#...#", ".###."],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    " ": ["....."] * 7,
}


def draw_text(cv, text, x, y, scale, color):
    cx = x
    for ch in text.upper():
        glyph = FONT.get(ch, FONT[" "])
        for row, line in enumerate(glyph):
            for col, px in enumerate(line):
                if px == "#":
                    cv.rect(cx + col * scale, y + row * scale,
                            scale, scale, color)
        cx += 6 * scale
    return cx - x


def star(cv, cx, cy, r, color):
    cv.polygon([(cx, cy - r), (cx + r * 0.28, cy - r * 0.28),
                (cx + r, cy), (cx + r * 0.28, cy + r * 0.28),
                (cx, cy + r), (cx - r * 0.28, cy + r * 0.28),
                (cx - r, cy), (cx - r * 0.28, cy - r * 0.28)], color)


# Scene, back to front -----------------------------------------------------

def paint_cabin(cv):
    # Wall: vertical gradient.
    for yy in range(H):
        t = yy / H
        cv.span(yy, 0, W, mix(WALL_TOP, WALL_BOT, t))
    # Wall panels with seams and rivets.
    for px in (36, 300, 560, 820):
        cv.rect(px, 0, 5, 1024, PANEL_DK)
    cv.rect(0, 812, 1024, 6, PANEL_DK)
    cv.rect(0, 818, 1024, 206, mix(WALL_BOT, PANEL_DK, 0.45))
    for px in (70, 150, 230, 640, 900, 970):
        for py in (60, 760, 880, 960):
            cv.circle(px, py, 6, METAL_DK)
            cv.circle(px - 2, py - 2, 2.5, METAL)
    # A pipe running along the top with elbow joints.
    cv.rect(0, 44, 1024, 30, METAL_DK)
    cv.rect(0, 50, 1024, 9, METAL)
    for px in (120, 470, 830):
        cv.rect(px, 38, 26, 42, C("#5d7386"))
        cv.rect(px + 4, 42, 6, 34, METAL)
    # Little wall sign.
    cv.rounded_rect(596, 896, 252, 74, 14, INK)
    cv.rounded_rect(602, 902, 240, 62, 10, C("#f7e8c3"))
    draw_text(cv, "ZERO-G", 628, 916, 5, RED_DK)
    # Blinking cabin lights.
    for px, col in ((880, RED), (928, YELLOW), (976, TEAL)):
        cv.circle(px, 128, 15, INK)
        cv.circle(px, 128, 11, col)
        cv.circle(px - 4, 124, 4, WHITE)
    # Vent grille, lower left.
    cv.rounded_rect(56, 856, 190, 108, 14, PANEL_DK)
    for i in range(5):
        cv.rounded_rect(76, 876 + i * 18, 150, 8, 4, C("#122c3a"))


def paint_window(cv):
    cx, cy, r_out, r_in = 712, 372, 302, 264
    # Drop shadow, rim, inner shadow.
    cv.circle(cx + 14, cy + 18, r_out + 6, C("#10283a"), alpha=0.55)
    cv.circle(cx, cy, r_out, METAL_DK)
    cv.circle(cx, cy, r_out - 16, METAL)
    cv.circle(cx, cy, r_in + 8, C("#54687c"))
    # Space inside the glass.
    for yy in range(int((cy - r_in) * SS), int((cy + r_in) * SS) + 1):
        fy = yy / SS
        dy = fy - cy
        if abs(dy) >= r_in:
            continue
        dx = math.sqrt(r_in * r_in - dy * dy)
        t = (fy - (cy - r_in)) / (2 * r_in)
        cv.span(yy, (cx - dx) * SS, (cx + dx) * SS, mix(SPACE2, SPACE, t))
    clip = (cx, cy, r_in)
    # Stars (fixed pseudo-random scatter, deterministic).
    seed = 1234567
    for _ in range(150):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sx = cx - r_in + (seed % 1000) / 1000.0 * 2 * r_in
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sy = cy - r_in + (seed % 1000) / 1000.0 * 2 * r_in
        if math.hypot(sx - cx, sy - cy) < r_in - 8:
            sr = 1.6 + (seed % 30) / 14.0
            cv.circle(sx, sy, sr, WHITE, clip=clip)
    for sx, sy, sr in ((560, 190, 13), (880, 210, 10), (640, 300, 8)):
        star(cv, sx, sy, sr, C("#ffe9a8"))
    # Earth: big blue limb rising across the lower window.
    ex, ey, er = 748, 612, 252
    cv.circle(ex, ey, er + 10, C("#7fd0ff"), clip=clip, alpha=0.5)
    cv.circle(ex, ey, er, EARTH, clip=clip)
    cv.circle(ex - 70, ey - 80, er - 60, EARTH_LT, clip=clip, alpha=0.55)
    # Continents: clustered blobs.
    land = [(640, 470, 62, 40), (690, 440, 48, 34), (612, 512, 40, 30),
            (668, 520, 34, 44), (820, 452, 56, 36), (872, 492, 42, 30),
            (800, 516, 30, 24), (720, 580, 66, 34), (660, 606, 44, 26)]
    for i, (lx, ly, lrx, lry) in enumerate(land):
        cv.ellipse(lx, ly, lrx, lry, LAND if i % 2 else LAND2, clip=clip)
    # Cloud swirls.
    clouds = [(612, 486, 44, 11), (764, 440, 52, 12), (884, 486, 40, 10),
              (706, 556, 60, 13), (856, 572, 46, 11), (646, 612, 42, 10)]
    for lx, ly, lrx, lry in clouds:
        cv.ellipse(lx, ly, lrx, lry, CLOUD, clip=clip, alpha=0.88)
        cv.ellipse(lx - lrx * 0.4, ly - 7, lrx * 0.45, lry * 0.8,
                   CLOUD, clip=clip, alpha=0.88)
    # Night-side shade over the lower right limb.
    pass
    cv.circle(ex + 150, ey + 60, er - 30, C("#123a75"), clip=clip,
              alpha=0.38)
    # Window bolts and a glass shine.
    for k in range(12):
        a = k * math.pi / 6
        bx, by = cx + (r_out - 24) * math.cos(a), cy + (r_out - 24) * math.sin(a)
        cv.circle(bx, by, 10, C("#54687c"))
        cv.circle(bx - 3, by - 3, 4, METAL)
    cv.polygon([(560, 150), (640, 130), (520, 430), (462, 420)],
               WHITE, alpha=0.10)
    cv.polygon([(668, 128), (700, 126), (580, 430), (552, 428)],
               WHITE, alpha=0.08)


def droplet(cv, cx, cy, r):
    cv.circle(cx, cy, r, C("#8fd8ff"), alpha=0.85)
    cv.circle(cx - r * 0.35, cy - r * 0.35, r * 0.32, WHITE, alpha=0.95)


def paint_corgi(cv):
    # Soft shadow so the dog floats off the wall.
    cv.ellipse(360, 862, 250, 42, C("#0d2436"), alpha=0.45)
    # Life-support backpack peeking out behind the suit.
    cv.rounded_rect(96, 470, 150, 250, 34, INK)
    cv.rounded_rect(106, 480, 130, 230, 26, METAL)
    cv.rounded_rect(124, 504, 94, 64, 12, TEAL)
    cv.circle(146, 606, 13, RED)
    cv.circle(184, 606, 13, YELLOW)
    cv.circle(146, 646, 13, C("#3a7bd5"))
    cv.rect(124, 682, 94, 12, METAL_DK)
    # Fluffy tail poking out of the suit, wagging in zero gravity.
    cv.ellipse(178, 716, 62, 44, INK)
    cv.ellipse(182, 712, 54, 37, ORANGE)
    cv.ellipse(150, 706, 34, 26, CREAM)
    # --- Suit body: a round little barrel of a torso. ---
    cv.outlined_ellipse(356, 626, 196, 178, SUIT, width=8)
    cv.ellipse(300, 560, 120, 96, WHITE, alpha=0.75)
    cv.ellipse(356, 700, 150, 96, SUIT_SH, alpha=0.55)
    # Belly patch and belt.
    cv.ellipse(368, 676, 104, 92, CREAM)
    cv.ellipse(368, 676, 104, 92, CREAM)
    cv.curve([(196, 726), (300, 762), (430, 762), (516, 720)], 20, RED)
    cv.rounded_rect(338, 736, 58, 34, 8, YELLOW)
    cv.rounded_rect(352, 744, 30, 18, 5, C("#c98f1d"))
    # Chest control panel with chunky buttons.
    cv.rounded_rect(286, 612, 132, 92, 16, INK)
    cv.rounded_rect(294, 620, 116, 76, 12, C("#33566b"))
    cv.rounded_rect(306, 632, 92, 24, 6, C("#9fe8d8"))
    cv.curve([(314, 646), (334, 636), (354, 650), (376, 638), (392, 646)],
             5, C("#157a6b"))
    for i, col in enumerate((RED, YELLOW, TEAL, C("#3a7bd5"))):
        cv.circle(316 + i * 26, 678, 10, col)
        cv.circle(313 + i * 26, 675, 3.5, WHITE)
    # Mission patch: a tiny planet with a ring.
    cv.circle(248, 632, 29, INK)
    cv.circle(248, 632, 24, C("#274b8f"))
    cv.circle(248, 634, 12, EARTH_LT)
    cv.ellipse(248, 638, 23, 7, YELLOW)
    cv.circle(248, 634, 11, EARTH_LT)
    # --- Short legs kicking, big boots. ---
    for lx, ly, ang in ((262, 764, -18), (452, 782, 14)):
        cv.outlined_ellipse(lx, ly - 34, 52, 62, SUIT, width=7)
        cv.ellipse(lx, ly + 22, 58, 34, INK)
        cv.ellipse(lx, ly + 16, 52, 30, RED)
        cv.ellipse(lx - 18, ly + 6, 24, 13, C("#ef7a6d"))
        cv.rect(lx - 52, ly + 34, 104, 12, RED_DK)
    # --- Head: big corgi ears first, then the face. ---
    for ex, flip in ((252, -1), (472, 1)):
        ear = [(ex, 302), (ex + flip * 44, 150), (ex + flip * 104, 272)]
        cv.outlined_polygon(ear, ORANGE, width=8)
        inner = [(ex + flip * 16, 284), (ex + flip * 44, 192),
                 (ex + flip * 80, 264)]
        cv.polygon(inner, PINK)
        cv.polygon([(ex + flip * 30, 270), (ex + flip * 44, 216),
                    (ex + flip * 64, 260)], C("#e57f96"))
    # Cheek fluff.
    cv.ellipse(214, 420, 62, 84, ORANGE)
    cv.ellipse(510, 420, 62, 84, ORANGE)
    cv.outlined_ellipse(362, 382, 176, 158, ORANGE, width=8)
    cv.ellipse(300, 300, 104, 66, C("#f2a355"), alpha=0.8)
    # White blaze and muzzle.
    cv.polygon([(362, 238), (402, 330), (420, 452), (362, 516),
                (304, 452), (322, 330)], CREAM)
    cv.ellipse(362, 462, 108, 76, CREAM)
    cv.ellipse(362, 500, 74, 44, WHITE)
    # Raised happy brows.
    cv.curve([(252, 330), (282, 312), (316, 322)], 11, ORANGE_DK)
    cv.curve([(408, 322), (442, 312), (472, 330)], 11, ORANGE_DK)
    # Big shiny eyes, both locked onto the noodles (to the right).
    for ex in (292, 432):
        cv.ellipse(ex, 376, 30, 36, INK)
        cv.ellipse(ex + 9, 380, 19, 25, C("#3a2b20"))
        cv.circle(ex + 15, 366, 9, WHITE)
        cv.circle(ex + 2, 392, 5, WHITE)
    # Nose.
    cv.ellipse(362, 446, 34, 25, INK)
    cv.ellipse(350, 438, 13, 8, C("#5a5470"))
    # Blush cheeks.
    cv.ellipse(246, 452, 34, 20, BLUSH, alpha=0.75)
    cv.ellipse(478, 452, 34, 20, BLUSH, alpha=0.75)
    # Slurping mouth: lips pursed around the incoming noodle, tongue out.
    cv.ellipse(402, 510, 44, 34, INK)
    cv.ellipse(402, 510, 35, 26, C("#8c3b47"))
    cv.ellipse(428, 536, 30, 17, PINK)
    cv.ellipse(428, 530, 22, 11, C("#fbc3cf"))
    cv.curve([(318, 496), (340, 516), (366, 520)], 8, INK)
    # One proud fang.
    cv.polygon([(344, 500), (358, 500), (350, 524)], WHITE)
    # --- Glass helmet bubble over the whole head. ---
    cv.circle(362, 362, 254, GLASS, alpha=0.13)
    cv.ring(362, 362, 254, 13, C("#d9f2ff"), alpha=0.95)
    cv.ring(362, 362, 254, 5, METAL_DK)
    # Collar ring where helmet meets suit.
    cv.ellipse(362, 596, 124, 23, METAL_DK)
    cv.ellipse(362, 589, 124, 23, METAL)
    cv.ellipse(362, 586, 106, 17, SUIT)
    for bx in (272, 322, 402, 452):
        cv.circle(bx, 592, 6, C("#54687c"))
    # Helmet shine.
    cv.curve([(212, 252), (258, 196), (336, 164)], 12, WHITE, alpha=0.4)
    cv.curve([(238, 292), (268, 240), (320, 208)], 6, WHITE, alpha=0.4)
    # Air hose from backpack to helmet.
    cv.curve([(150, 500), (96, 420), (128, 322), (196, 268)], 26, INK)
    cv.curve([(150, 500), (96, 420), (128, 322), (196, 268)], 17, YELLOW)
    cv.circle(196, 268, 20, METAL_DK)
    cv.circle(196, 268, 12, METAL)


def paint_ramen(cv):
    # The cup, held out in front, tilted as it drifts.
    cup = [(556, 618), (792, 592), (758, 812), (592, 830)]
    cv.polygon([(x + 10, y + 14) for x, y in cup], C("#0d2436"), alpha=0.4)
    cv.outlined_polygon(cup, RED, width=8)
    cv.polygon([(570, 690), (782, 666), (772, 740), (580, 762)], CREAM)
    draw_text(cv, "RAMEN", 634, 690, 4.6, RED_DK)
    # Little paw print on the cup.
    cv.ellipse(674, 788, 20, 15, RED)
    for tx in (646, 666, 688, 706):
        cv.ellipse(tx, 766, 8, 11, RED)
    # Cup rim and broth.
    cv.ellipse(674, 606, 126, 40, INK)
    cv.ellipse(674, 604, 118, 35, C("#fff8ec"))
    cv.ellipse(674, 606, 106, 29, BROTH)
    # A proud mound of noodles in the cup.
    for i, (nx, ny, nr) in enumerate(((620, 592, 34), (672, 578, 40),
                                      (724, 592, 34), (648, 604, 30),
                                      (702, 604, 30))):
        cv.ellipse(nx, ny, nr, nr * 0.55, NOODLE if i % 2 else NOODLE_DK)
    for pts in ([(592, 596), (632, 578), (672, 594), (712, 576), (752, 592)],
                [(606, 610), (648, 592), (690, 608), (730, 592)],
                [(626, 580), (664, 566), (706, 580)]):
        cv.curve(pts, 9, NOODLE)
        cv.curve([(x, y - 4) for x, y in pts], 4, C("#ffe9a0"))
    # Spring onion confetti on the broth.
    for gx, gy in ((612, 606), (656, 616), (712, 612), (738, 600),
                   (684, 594)):
        cv.ring(gx, gy, 7, 5, C("#3fae5a"))
    # Front arm reaching from the suit to grip the chopsticks.
    cv.curve([(492, 618), (566, 566), (622, 512)], 74, INK)
    cv.curve([(492, 618), (566, 566), (622, 512)], 60, SUIT)
    cv.curve([(520, 592), (566, 552)], 60, SUIT_SH)
    cv.curve([(492, 618), (566, 566), (622, 512)], 60, SUIT)
    # Glove paw wrapped around the sticks.
    cv.outlined_ellipse(634, 504, 46, 40, ORANGE, width=7)
    cv.ellipse(618, 486, 20, 15, CREAM)
    for fx in (612, 636, 658):
        cv.curve([(fx, 478), (fx + 4, 500), (fx, 522)], 7, ORANGE_DK)
    # Other paw steadying the cup from below-left.
    cv.curve([(470, 712), (536, 742), (584, 738)], 66, INK)
    cv.curve([(470, 712), (536, 742), (584, 738)], 52, SUIT)
    cv.outlined_ellipse(596, 738, 42, 36, ORANGE, width=7)
    cv.ellipse(584, 722, 17, 12, CREAM)
    # Chopsticks, crossed a little in the struggle.
    cv.line(596, 452, 742, 606, 15, INK)
    cv.line(596, 452, 742, 606, 9, C("#b5763a"))
    cv.line(648, 446, 700, 612, 15, INK)
    cv.line(648, 446, 700, 612, 9, C("#cf8b47"))
    # The lifted noodle bundle: wavy strands from cup to sticks to mouth.
    strands = [
        [(700, 600), (676, 540), (700, 486), (664, 446)],
        [(726, 596), (706, 536), (728, 484), (692, 450)],
        [(674, 604), (648, 548), (668, 492), (638, 452)],
        [(748, 590), (734, 532), (752, 486), (716, 454)],
    ]
    for pts in strands:
        cv.curve(pts, 11, NOODLE_DK)
        cv.curve(pts, 7, NOODLE)
    # One heroic strand escapes all the way to the corgi's mouth,
    # threading through a little port in the helmet glass.
    hero = [(664, 446), (606, 428), (556, 458), (506, 476), (452, 496),
            (408, 506)]
    cv.curve(hero, 13, NOODLE_DK)
    cv.curve(hero, 8, NOODLE)
    cv.curve([(x, y - 3) for x, y in hero], 3.5, C("#ffe9a0"))
    # Helmet noodle port where the strand crosses the glass.
    cv.circle(602, 434, 21, METAL_DK)
    cv.circle(602, 434, 14, METAL)
    cv.circle(602, 434, 8, INK)
    cv.curve([(556, 458), (506, 476), (452, 496), (408, 506)], 8, NOODLE)
    # Broth droplets escaping in every direction.
    for dx, dy, dr in ((770, 520, 15), (812, 576, 11), (742, 452, 10),
                       (560, 540, 9), (828, 660, 13), (520, 640, 8),
                       (786, 742, 9), (640, 404, 8)):
        droplet(cv, dx, dy, dr)
    # A runaway egg and a narutomaki, orbiting the cup.
    cv.outlined_ellipse(848, 470, 44, 36, WHITE, width=6)
    cv.circle(848, 470, 19, C("#ffb340"))
    cv.circle(841, 463, 6, C("#ffd98a"))
    cv.outlined_ellipse(142, 168, 36, 32, WHITE, width=6)
    cv.ring(142, 168, 20, 8, PINK)
    cv.ring(142, 168, 9, 7, C("#e57f96"))
    # Seasoning packet drifting away, trailing sparkles.
    pkt = [(866, 792), (946, 762), (966, 838), (888, 868)]
    cv.outlined_polygon(pkt, TEAL, width=6)
    cv.polygon([(880, 806), (938, 784), (946, 816), (890, 838)], CREAM)
    star(cv, 916, 812, 13, RED)
    # Motion arcs: the slow tumble of a dog who has lost the plot.
    cv.curve([(120, 640), (84, 740), (116, 842)], 9, C("#5d8aa0"))
    for sx, sy, sr in ((150, 220, 15), (920, 140, 12), (96, 360, 10),
                       (950, 920, 14), (420, 120, 11)):
        star(cv, sx, sy, sr, YELLOW)


def paint():
    cv = Canvas()
    paint_cabin(cv)
    paint_window(cv)
    paint_corgi(cv)
    paint_ramen(cv)
    return cv


def downsample(cv):
    """Box-downsample the supersampled buffer to the final size."""
    out = bytearray(OUT_W * OUT_H * 3)
    src = cv.buf
    row = W * 3
    for y in range(OUT_H):
        a = (2 * y) * row
        b = a + row
        o = y * OUT_W * 3
        for x in range(OUT_W):
            i = a + x * 6
            j = b + x * 6
            out[o] = (src[i] + src[i + 3] + src[j] + src[j + 3]) >> 2
            out[o + 1] = (src[i + 1] + src[i + 4] + src[j + 1] +
                          src[j + 4]) >> 2
            out[o + 2] = (src[i + 2] + src[i + 5] + src[j + 2] +
                          src[j + 5]) >> 2
            o += 3
    return bytes(out)


def write_png(path, rgb):
    raw = bytearray()
    stride = OUT_W * 3
    for y in range(OUT_H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack(">IIBBBBB", OUT_W, OUT_H, 8, 2,
                                      0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
           chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)
    os.chmod(path, 0o644)


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    if not os.path.isdir(out_dir):
        # Local preview runs: fall back beside this file, resolved from
        # __file__ (never from the process working directory).
        out_dir = os.path.dirname(os.path.abspath(__file__))
    os.makedirs(out_dir, exist_ok=True)
    rgb = downsample(paint())
    write_png(os.path.join(out_dir, "entry.png"), rgb)


if __name__ == "__main__":
    main()
