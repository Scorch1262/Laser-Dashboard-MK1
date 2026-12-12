"""QR-Code-Erzeugung nach ISO/IEC 18004 (Byte-Modus, UTF-8, Versionen 1–40, Fehlerkorrektur L/M/Q/H).

Eigene, abhängigkeitsfreie Umsetzung (Ablauf wie in der Norm beschrieben: Daten kodieren,
Reed-Solomon-Fehlerkorrektur, Blöcke verschachteln, Module platzieren, beste Maske wählen).
"""

import numpy as np

ECL_INDEX = {"L": 0, "M": 1, "Q": 2, "H": 3}
ECL_FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}

# Fehlerkorrektur-Codewörter je Block und Anzahl Blöcke, Index = Version (0 unbenutzt)
ECC_PER_BLOCK = (
    (-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28, 28, 28, 30, 30, 26, 28, 30,
     30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26, 28, 28, 28, 28, 28, 28,
     28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28),
    (-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30, 28, 30, 30, 30, 30, 28, 30,
     30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    (-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28, 30, 24, 30, 30, 30, 30, 30,
     30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
)
NUM_BLOCKS = (
    (-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8, 8, 9, 9, 10, 12, 12, 12, 13, 14, 15, 16, 17,
     18, 19, 19, 20, 21, 22, 24, 25),
    (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29,
     31, 33, 35, 37, 38, 40, 43, 45, 47, 49),
    (-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8, 8, 10, 12, 16, 12, 17, 16, 18, 21, 20, 23, 23, 25, 27, 29, 34, 34, 35, 38,
     40, 43, 45, 48, 51, 53, 56, 59, 62, 65, 68),
    (-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25, 25, 34, 30, 32, 35, 37, 40, 42, 45,
     48, 51, 54, 57, 60, 63, 66, 70, 74, 77, 81),
)


# ---------------------------------------------------------------- Reed-Solomon (GF(256), Polynom 0x11D)
def _gf_mul(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---------------------------------------------------------------- Kapazität
def _raw_data_modules(ver):
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        numalign = ver // 7 + 2
        result -= (25 * numalign - 10) * numalign - 55
        if ver >= 7:
            result -= 36
    return result


def _data_codewords(ver, ecl):
    e = ECL_INDEX[ecl]
    return _raw_data_modules(ver) // 8 - ECC_PER_BLOCK[e][ver] * NUM_BLOCKS[e][ver]


def _alignment_positions(ver):
    if ver == 1:
        return []
    numalign = ver // 7 + 2
    step = (ver * 8 + numalign * 3 + 5) // (numalign * 4 - 4) * 2
    size = ver * 4 + 17
    return sorted([size - 7 - i * step for i in range(numalign - 1)] + [6])


# ---------------------------------------------------------------- Kodieren
def _encode_data(data, ver, ecl):
    count_bits = 8 if ver <= 9 else 16
    bits = [0, 1, 0, 0]  # Byte-Modus
    bits += [(len(data) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for b in data:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    cap = _data_codewords(ver, ecl) * 8
    bits += [0] * min(4, cap - len(bits))
    bits += [0] * ((8 - len(bits) % 8) % 8)
    out = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(out) < cap // 8:
        out.append(pad)
        pad ^= 0xEC ^ 0x11
    return out


def _add_ecc_and_interleave(data, ver, ecl):
    e = ECL_INDEX[ecl]
    numblocks = NUM_BLOCKS[e][ver]
    eclen = ECC_PER_BLOCK[e][ver]
    raw = _raw_data_modules(ver) // 8
    numshort = numblocks - raw % numblocks
    shortlen = raw // numblocks
    div = _rs_divisor(eclen)
    blocks, k = [], 0
    for i in range(numblocks):
        n = shortlen - eclen + (0 if i < numshort else 1)
        dat = list(data[k:k + n])
        k += n
        ecc = _rs_remainder(dat, div)
        if i < numshort:
            dat.append(0)
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != shortlen - eclen or j >= numshort:
                out.append(blk[i])
    return out


class _Matrix:
    def __init__(self, ver):
        self.ver = ver
        self.size = ver * 4 + 17
        self.mod = np.zeros((self.size, self.size), dtype=bool)
        self.func = np.zeros((self.size, self.size), dtype=bool)

    def set_func(self, x, y, dark):
        self.mod[y, x] = dark
        self.func[y, x] = True

    def draw_function_patterns(self, ecl):
        s = self.size
        for i in range(s):
            self.set_func(6, i, i % 2 == 0)
            self.set_func(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (s - 4, 3), (3, s - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < s and 0 <= y < s:
                        self.set_func(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _alignment_positions(self.ver)
        n = len(pos)
        for i in range(n):
            for j in range(n):
                if (i == 0 and j == 0) or (i == 0 and j == n - 1) or (i == n - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_func(pos[i] + dx, pos[j] + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format_bits(ecl, 0)
        self.draw_version()

    def draw_format_bits(self, ecl, mask):
        s = self.size
        data = ECL_FORMAT_BITS[ecl] << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            self.set_func(8, i, bit(i))
        self.set_func(8, 7, bit(6))
        self.set_func(8, 8, bit(7))
        self.set_func(7, 8, bit(8))
        for i in range(9, 15):
            self.set_func(14 - i, 8, bit(i))
        for i in range(8):
            self.set_func(s - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_func(8, s - 15 + i, bit(i))
        self.set_func(8, s - 8, True)  # immer dunkles Modul

    def draw_version(self):
        if self.ver < 7:
            return
        rem = self.ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = self.ver << 12 | rem
        for i in range(18):
            b = (bits >> i) & 1 == 1
            a, c = self.size - 11 + i % 3, i // 3
            self.set_func(a, c, b)
            self.set_func(c, a, b)

    def draw_codewords(self, data):
        s = self.size
        i, total = 0, len(data) * 8
        right = s - 1
        while right >= 1:
            if right == 6:
                right = 5
            upward = ((right + 1) & 2) == 0
            for vert in range(s):
                y = s - 1 - vert if upward else vert
                for j in range(2):
                    x = right - j
                    if not self.func[y, x] and i < total:
                        self.mod[y, x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2


def _mask_pattern(mask, size):
    y, x = np.mgrid[0:size, 0:size]
    return [
        (x + y) % 2 == 0,
        y % 2 == 0,
        x % 3 == 0,
        (x + y) % 3 == 0,
        (x // 3 + y // 2) % 2 == 0,
        x * y % 2 + x * y % 3 == 0,
        (x * y % 2 + x * y % 3) % 2 == 0,
        ((x + y) % 2 + x * y % 3) % 2 == 0,
    ][mask]


def _runs_penalty(line):
    pen, run, prev = 0, 0, None
    for v in line:
        if v == prev:
            run += 1
        else:
            if run >= 5:
                pen += 3 + run - 5
            run, prev = 1, v
    if run >= 5:
        pen += 3 + run - 5
    return pen


_FINDER_A = np.array([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], dtype=np.int8)
_FINDER_B = _FINDER_A[::-1].copy()


def _penalty(m):
    s = m.shape[0]
    pen = 0
    for r in range(s):
        pen += _runs_penalty(m[r].tolist())
        pen += _runs_penalty(m[:, r].tolist())
    blk = m[:-1, :-1]
    same = (blk == m[1:, :-1]) & (blk == m[:-1, 1:]) & (blk == m[1:, 1:])
    pen += 3 * int(same.sum())
    # Muster ähnlich den Suchmustern (mit heller Ruhezone am Rand)
    p = np.pad(m.astype(np.int8), 4, constant_values=0)
    win = np.lib.stride_tricks.sliding_window_view
    for arr in (p, p.T):
        w = win(arr, 11, axis=1)
        pen += 40 * int(((w == _FINDER_A).all(axis=2)).sum() + ((w == _FINDER_B).all(axis=2)).sum())
    dark = int(m.sum())
    total = s * s
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    pen += 10 * max(0, k)
    return pen


def capacity(ver, ecl):
    """Maximale Anzahl Bytes in einer Version/Fehlerkorrekturstufe."""
    head = 4 + (8 if ver <= 9 else 16)
    return (_data_codewords(ver, ecl) * 8 - head) // 8


def encode(text, ecl="M", min_version=1):
    """Text -> (Modulmatrix als bool-Array (True = dunkel), Version)."""
    ecl = ecl if ecl in ECL_INDEX else "M"
    data = str(text).encode("utf-8")
    ver = None
    for v in range(max(1, int(min_version)), 41):
        if len(data) <= capacity(v, ecl):
            ver = v
            break
    if ver is None:
        raise ValueError(f"Text zu lang für einen QR-Code ({len(data)} Bytes, max. {capacity(40, ecl)} "
                         f"bei Fehlerkorrektur {ecl})")
    words = _add_ecc_and_interleave(_encode_data(data, ver, ecl), ver, ecl)
    best, best_pen = None, None
    base = _Matrix(ver)
    base.draw_function_patterns(ecl)
    base.draw_codewords(words)
    for mask in range(8):
        q = _Matrix(ver)
        q.mod, q.func = base.mod.copy(), base.func.copy()
        q.mod ^= _mask_pattern(mask, q.size) & ~q.func
        q.draw_format_bits(ecl, mask)
        pen = _penalty(q.mod)
        if best_pen is None or pen < best_pen:
            best, best_pen = q.mod, pen
    return best, ver


# ---------------------------------------------------------------- Inhalte
def _wifi_escape(s):
    out = ""
    for ch in str(s):
        if ch in '\\;,:"':
            out += "\\"
        out += ch
    return out


def payload(el):
    """Inhalt des QR-Codes aus den Element-Feldern."""
    mode = el.get("qr_mode", "text")
    if mode == "wifi":
        enc = el.get("wifi_enc") if el.get("wifi_enc") in ("WPA", "WEP", "nopass") else "WPA"
        ssid = _wifi_escape(el.get("wifi_ssid", ""))
        if not ssid:
            raise ValueError("WLAN-Name (SSID) fehlt")
        s = f"WIFI:T:{enc};S:{ssid};"
        if enc != "nopass":
            s += f"P:{_wifi_escape(el.get('wifi_pw', ''))};"
        if el.get("wifi_hidden"):
            s += "H:true;"
        return s + ";"
    text = str(el.get("text", ""))
    if not text.strip():
        raise ValueError("Kein Text für den QR-Code eingegeben")
    return text


def info(el):
    m, ver = encode(payload(el), el.get("qr_ecl", "M"))
    border = int(el.get("qr_border", 2))
    return {"version": ver, "modules": int(m.shape[0]), "total": int(m.shape[0]) + 2 * border}
