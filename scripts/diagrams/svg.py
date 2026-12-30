"""Small helpers for the tutorial diagrams: lanes, boxes, arrows and labels."""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "img/bill/tutorials"
SANS = "-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei','Noto Sans CJK SC',sans-serif"
MONO = "'SFMono-Regular',Menlo,Consolas,'DejaVu Sans Mono',monospace"
INK, MUTED, LINE = "#1f2937", "#5b6472", "#64748b"
# name: (lane background, border, text/accent)
COLORS = {
    "client": ("#eef4ff", "#9dbcf5", "#1d4ed8"),
    "kernel": ("#fff4e8", "#f2b98a", "#b4490a"),
    "server": ("#ecf8f1", "#93cfae", "#0b6e4f"),
    "plain": ("#f6f7f9", "#cfd5de", "#475569"),
}


class Diagram:
    def __init__(self, width: int, height: int, title: str):
        self.width, self.height, self.title = width, height, title
        self.parts: list[str] = []

    def text(self, x, y, s, size=13, color=INK, anchor="middle", mono=False, bold=False):
        self.parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}"'
            f' font-family="{MONO if mono else SANS}"{" font-weight=\"600\"" if bold else ""}>{escape(s)}</text>')

    def lane(self, x, y, w, h, title, kind):
        fill, border, accent = COLORS[kind]
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{border}"/>')
        self.text(x + 14, y + 23, title, 14, accent, "start", bold=True)

    def box(self, x, y, w, h, title, note="", kind="plain", mono=True, size=12.5):
        _, border, accent = COLORS[kind]
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fff" stroke="{border}" stroke-width="1.3"/>')
        cx, cy = x + w / 2, y + h / 2
        self.text(cx, cy - 3 if note else cy + 5, title, size, accent, mono=mono, bold=True)
        if note:
            self.text(cx, cy + 14, note, 12, MUTED)

    def arrow(self, points, dashed=False, color=LINE, plain=False):
        path = "M" + " L".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        head = "" if plain else f' marker-end="url(#a{color[1:]})"'
        self.parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"{dash}{head}/>')

    def tag(self, x, y, s, color=INK, mono=True, size=11.5):
        """A label with a white background, for text on top of an arrow."""
        w = sum(size * (1.02 if ord(c) > 0x2e80 else .62) for c in s) + 10
        self.parts.append(f'<rect x="{x - w / 2:.1f}" y="{y - 11}" width="{w:.1f}" height="17" rx="4" fill="#fff" stroke="#e2e6ec"/>')
        self.text(x, y + 2, s, size, color, mono=mono)

    def save(self, name: str):
        colors = {LINE} | {c[2] for c in COLORS.values()}
        heads = "".join(
            f'<marker id="a{c[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7"'
            f' orient="auto"><path d="M0,0 L10,5 L0,10Z" fill="{c}"/></marker>' for c in sorted(colors))
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}"'
            f' width="{self.width}" height="{self.height}" role="img"><title>{escape(self.title)}</title>'
            f'<defs>{heads}</defs><rect width="100%" height="100%" fill="#fff"/>' + "\n".join(self.parts) + "</svg>\n",
            encoding="utf-8")
