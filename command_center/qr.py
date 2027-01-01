"""QR codes for labels, as an SVG drawing. Text of up to 213 bytes, readable with 15% of it damaged."""

from __future__ import annotations

# For versions 1 to 10 at level M: (error correction bytes in each block, data bytes in each block)
BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32] * 2), 5: (24, [43] * 2), 6: (16, [27] * 4), 7: (18, [31] * 4),
          8: (22, [38] * 2 + [39] * 2), 9: (22, [36] * 3 + [37] * 2), 10: (26, [43] * 4 + [44])}
ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
MASKS = (lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
         lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
         lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0)

EXP, LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = EXP[_i + 255] = _x
    LOG[_x] = _i
    _x = _x << 1 ^ (0x11D if _x & 0x80 else 0)


def _correction(data: list[int], count: int) -> list[int]:
    """Reed-Solomon: the remainder of the data divided by the generator polynomial."""
    generator = [1]
    for i in range(count):
        generator = [a ^ (EXP[LOG[b] + i] if b else 0) for a, b in zip(generator + [0], [0] + generator)]
    rest = [0] * count
    for byte in data:
        factor = byte ^ rest[0]
        rest = rest[1:] + [0]
        if factor:
            rest = [r ^ (EXP[LOG[g] + LOG[factor]] if g else 0) for r, g in zip(rest, generator[1:])]
    return rest


def _bits(value: int, count: int) -> list[int]:
    return [value >> i & 1 for i in reversed(range(count))]


def _remainder(value: int, divisor: int, degree: int) -> int:
    rest = value << degree
    while rest.bit_length() > degree:
        rest ^= divisor << rest.bit_length() - degree - 1
    return rest


def _words(data: bytes, version: int) -> list[int]:
    count, blocks = BLOCKS[version]
    bits = _bits(4, 4) + _bits(len(data), 8 if version < 10 else 16) + [b for byte in data for b in _bits(byte, 8)]
    room = 8 * sum(blocks)
    bits += [0] * min(4, room - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(sum(blocks) - len(words))]
    parts, at = [], 0
    for size in blocks:
        parts.append(words[at:at + size])
        at += size
    checks = [_correction(part, count) for part in parts]
    return ([p[i] for i in range(max(blocks)) for p in parts if i < len(p)] + [c[i] for i in range(count) for c in checks])


def _penalty(grid: list[list[int]]) -> int:
    size, score = len(grid), 0
    finder = ([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1])
    for lines in (grid, [list(column) for column in zip(*grid)]):
        for line in lines:
            run = 1
            for a, b in zip(line, line[1:] + [None]):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            score += 40 * sum(line[i:i + 11] in finder for i in range(size - 10))
    score += 3 * sum(grid[r][c] == grid[r + 1][c] == grid[r][c + 1] == grid[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = 100 * sum(map(sum, grid)) / size**2
    return score + 10 * int(abs(dark - 50) // 5)


def matrix(text: str) -> list[list[int]]:
    """Rows of 1 (dark) and 0 (light), without the margin. Raises ValueError when the text is too long."""
    data = text.encode()
    version = next((v for v, (_, blocks) in BLOCKS.items() if len(data) + (2 if v < 10 else 3) <= sum(blocks)), None)
    if version is None:
        raise ValueError("The text is too long for a QR code")
    size = 17 + 4 * version
    grid: list[list[int | None]] = [[None] * size for _ in range(size)]

    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):  # the three large corners, with a light edge
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < size and 0 <= left + c < size:
                    ring = max(abs(r - 3), abs(c - 3))
                    grid[top + r][left + c] = int(ring in (0, 1, 3))
    for r in ALIGNMENT[version]:
        for c in ALIGNMENT[version]:
            if grid[r][c] is None:
                for y in range(-2, 3):
                    for x in range(-2, 3):
                        grid[r + y][c + x] = int(max(abs(y), abs(x)) != 1)
    for i in range(8, size - 8):
        grid[6][i] = grid[i][6] = 1 - i % 2
    grid[size - 8][8] = 1
    format_places = [[(8, i) for i in (0, 1, 2, 3, 4, 5, 7, 8)] + [(i, 8) for i in (7, 5, 4, 3, 2, 1, 0)],
                     [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]]
    for r, c in format_places[0] + format_places[1]:
        grid[r][c] = 0
    if version >= 7:
        value = version << 12 | _remainder(version, 0x1F25, 12)
        for i in range(18):
            grid[i // 3][size - 11 + i % 3] = grid[size - 11 + i % 3][i // 3] = value >> i & 1

    bits = iter([b for word in _words(data, version) for b in _bits(word, 8)])
    free = []
    column, upward = size - 1, True
    while column > 0:
        if column == 6:
            column -= 1
        for r in reversed(range(size)) if upward else range(size):
            free += [(r, c) for c in (column, column - 1) if grid[r][c] is None]
        column, upward = column - 2, not upward
    values = [(r, c, next(bits, 0)) for r, c in free]

    best = None
    for number, mask in enumerate(MASKS):
        for r, c, bit in values:
            grid[r][c] = bit ^ mask(r, c)
        value = (number << 10 | _remainder(number, 0x537, 10)) ^ 0x5412  # level M is 00
        for places in format_places:
            for (r, c), bit in zip(places, _bits(value, 15)):
                grid[r][c] = bit
        score = _penalty(grid)
        if best is None or score < best[0]:
            best = score, [row[:] for row in grid]
    return best[1]


def svg(text: str) -> bytes:
    grid = matrix(text)
    size = len(grid) + 8  # a light margin of 4, which readers need
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(grid) for c, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
            f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{path}" fill="#000"/></svg>').encode()
