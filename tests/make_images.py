"""Draw the synthetic test frames: a tangled failed print and an intact one."""
import math, random, subprocess
from pathlib import Path
W, H = 1280, 720
def scene(failed):
    r = random.Random(7)
    px = bytearray()
    for y in range(H):
        for x in range(W):
            if y < 250: c = (38 + y // 12,) * 3
            else:
                g = 62 + (y - 250) // 14 + ((x * 7919 + y * 104729) % 9)
                c = (g, g - 2, g - 8)
            px += bytes(c)
    def dot(x, y, rad, col, shade=True):
        for j in range(int(y - rad), int(y + rad) + 1):
            for i in range(int(x - rad), int(x + rad) + 1):
                if 0 <= i < W and 0 <= j < H and (i - x) ** 2 + (j - y) ** 2 <= rad * rad:
                    k = 1.15 - .55 * ((j - y + rad) / (2 * rad)) if shade else 1
                    o = (j * W + i) * 3; px[o:o+3] = bytes(min(255, int(v * k)) for v in col)
    def rect(x0, y0, x1, y1, f):
        for j in range(y0, y1):
            for i in range(x0, x1):
                o = (j * W + i) * 3; px[o:o+3] = bytes(max(0, min(255, v)) for v in f(i, j))
    orange = (235, 120, 35)
    top = 560 if failed else 380
    rect(500, top, 780, 620, lambda i, j: tuple(int(v * (.82 if j % 5 else .66)) for v in orange))
    for k in range(40):
        rect(500 + k, top - k // 2 - 1, 780 + k, top - k // 2, lambda i, j: orange)
        rect(780 + k, top - k // 2, 781 + k, 620 - k // 2, lambda i, j: tuple(int(v * (.55 if j % 5 else .45)) for v in orange))
    if failed:
        for s in range(95):
            x, y, a, turn = r.uniform(480, 830), r.uniform(400, 600), r.uniform(0, 6.3), 0
            col = tuple(int(v * r.uniform(.65, 1.05)) for v in orange)
            for _ in range(r.randint(120, 330)):
                turn = max(-.16, min(.16, turn + r.uniform(-.035, .035))); a += turn
                x += 2.4 * math.cos(a) + (650 - x) * .004; y += 1.7 * math.sin(a) + (505 - y) * .006
                dot(x, y, 2.6, col)
    # toolhead
    rect(560, 60, 760, 250, lambda i, j: (24, 24, 27) if (i - 560) % 60 > 3 else (52, 52, 56))
    ntop = 250
    for j in range(ntop, ntop + 60):
        w = 34 - (j - ntop) // 2
        rect(660 - w, j, 660 + w, j + 1, lambda i, jj: (150, 130, 85))
    return bytes(px)
for name, failed in (("fake-failure", True), ("fake-ok", False)):
    out = Path(__file__).parent / f"{name}.jpg"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-i", "-",
                    "-vf", "gblur=0.8,noise=alls=6", "-frames:v", "1", "-q:v", "3", str(out)], input=scene(failed), check=True)
    print(out)
