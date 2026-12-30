"""Two diagram shapes shared by most chapters: stacked layers and swimlane call paths."""
from scripts.diagrams.svg import COLORS, MUTED, Diagram

W = 800


def text_width(s, size, mono=False):
    return sum(size * (1.02 if ord(c) > 0x2e80 else .62 if mono else .56) for c in s)


def _box(d, x, y, w, h, title, note, kind):
    mono = title.isascii()
    size = 12.5 if text_width(title, 12.5, mono) <= w - 8 else 11
    need = max(text_width(title, size, mono), text_width(note, 12))
    if need > w - 8:
        raise ValueError(f"文字超出方框（{need:.0f} > {w - 8:.0f}）：{title} / {note}")
    d.box(x, y, w, h, title, note, kind, mono=mono, size=size)


def layers(name, title, rows, links=()):
    """rows: [(lane title, kind, [(box title, note), ...])], drawn top to bottom.

    links: [((row, col), (row, col), label)]; without links, each layer points to the next.
    """
    height, gap = 92, 40
    d = Diagram(W, 16 + len(rows) * height + (len(rows) - 1) * gap, title)
    pos = {}
    for r, (lane, kind, boxes) in enumerate(rows):
        y = 8 + r * (height + gap)
        d.lane(8, y, W - 16, height, lane, kind)
        w = (W - 40 - 12 * (len(boxes) - 1)) / len(boxes)
        for c, (t, note) in enumerate(boxes):
            x = 20 + c * (w + 12)
            _box(d, x, y + 34, w, 48, t, note, kind)
            pos[r, c] = (x + w / 2, y + 34, y + 82)
    if not links:
        for r in range(len(rows) - 1):
            y = 8 + r * (height + gap) + height
            d.arrow([(W / 2, y), (W / 2, y + gap - 2)], color=COLORS[rows[r][1]][2])
    tags = []
    for a, b, label in links:
        (ax, atop, abot), (bx, btop, bbot) = pos[a], pos[b]
        down = b[0] > a[0]
        color = COLORS[rows[a[0]][1]][2]
        start, end = (abot, btop - 2) if down else (atop, bbot + 2)
        mid = (abot + 10 + gap / 2) if down else (atop - 34 - gap / 2)
        pts = [(ax, start), (bx, end)] if abs(ax - bx) < 1 else [(ax, start), (ax, mid), (bx, mid), (bx, end)]
        d.arrow(pts, color=color)
        if label:
            tags.append(((ax + bx) / 2, mid + 2, label))
    for x, y, label in tags:
        d.tag(x, y, label, mono=label.isascii())
    d.save(name)


def swimlanes(name, title, lanes, steps):
    """lanes: [(title, kind)]. steps: [(lane index, title, note[, label on the incoming arrow])]."""
    pitch, box_h, top = 66, 46, 44
    lane_gap = 12
    w = (W - 16 - lane_gap * (len(lanes) - 1)) / len(lanes)
    height = top + pitch * len(steps) - 12
    d = Diagram(W, height + 10, title)
    xs = [8 + i * (w + lane_gap) for i in range(len(lanes))]
    for x, (t, kind) in zip(xs, lanes):
        if text_width(t, 14) > w - 20:
            raise ValueError(f"泳道标题太长：{t}")
        d.lane(x, 8, w, height, t, kind)
    tags = []
    for i, step in enumerate(steps):
        lane, t, note, *label = step
        x, y = xs[lane], top + i * pitch
        cx = x + w / 2
        if i:
            prev = steps[i - 1][0]
            color = COLORS[lanes[prev][1]][2]
            py = y - pitch
            if prev == lane:
                d.arrow([(cx, py + box_h), (cx, y - 2)], color=color)
                if label:
                    tags.append((cx, py + box_h + 11, label[0]))
            else:
                right = lane > prev
                edge = xs[prev] + (w - 10 if right else 10)
                d.arrow([(edge, py + box_h / 2), (cx, py + box_h / 2), (cx, y - 2)], color=color)
                if label:
                    near = x if right else x + w
                    tags.append(((near + cx) / 2 if abs(lane - prev) == 1 else cx, py + box_h / 2, label[0]))
        _box(d, x + 10, y, w - 20, box_h, t, note, lanes[lane][1])
    for x, y, label in tags:
        d.tag(x, y, label, mono=label.isascii())
    d.save(name)
