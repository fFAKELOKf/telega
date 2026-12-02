import json

FRAME_SIDE = 32
FRAME_BYTES = FRAME_SIDE**2
HASH_BITS = 128
SIMILAR_LIMIT = 22


def perceptual_hash(frame: bytes, margin: int) -> str:
    side = FRAME_SIDE - 2 * margin
    cells = []
    for y in range(9):
        row = []
        for x in range(9):
            left, top = margin + x * side // 9, margin + y * side // 9
            right, bottom = margin + (x + 1) * side // 9, margin + (y + 1) * side // 9
            values = [
                frame[offset * FRAME_SIDE + px]
                for offset in range(top, bottom)
                for px in range(left, right)
            ]
            row.append(sum(values) / len(values))
        cells.append(row)
    result = 0
    for y in range(8):
        for x in range(8):
            result = (result << 1) | (cells[y][x] > cells[y][x + 1])
            result = (result << 1) | (cells[y][x] > cells[y + 1][x])
    return f"{result:032x}"


def frame_hashes(frame: bytes) -> list[str]:
    if len(frame) != FRAME_BYTES or max(frame) - min(frame) < 20:
        return []
    return [perceptual_hash(frame, 0), perceptual_hash(frame, 3)]


def visual_distance(left: str, right: str) -> int | None:
    try:
        hashes_left = [int(code, 16) for code in json.loads(left)]
        hashes_right = [int(code, 16) for code in json.loads(right)]
    except (TypeError, ValueError):
        return None
    return min(((a ^ b).bit_count() for a in hashes_left for b in hashes_right), default=None)
