"""Dark, crimson PNG charts (Pillow) matching the platform design."""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BG = (9, 9, 11)
SURFACE = (17, 17, 27)
GRID = (38, 38, 52)
RED = (239, 29, 43)
WHITE = (255, 255, 255)
GRAY = (150, 150, 162)


def _font(size, bold=False):
    candidates = [
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf' if bold else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
        Path('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf' if bold else '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'),
    ]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def bar_chart_png(title, items, suffix='', max_value=None, width=1100, height=620):
    """items: list of (label, numeric value). Returns PNG bytes."""
    image = Image.new('RGB', (width, height), BG)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle([18, 18, width - 18, height - 18], radius=28, fill=SURFACE)
    draw.text((44, 34), str(title)[:70], font=_font(30, bold=True), fill=WHITE)
    items = list(items)[:24]
    if not items:
        draw.text((44, height // 2), 'Ma’lumot yetarli emas', font=_font(26), fill=GRAY)
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        return buffer.getvalue()
    left, right = 60, width - 60
    top, bottom = 110, height - 90
    plot_w, plot_h = right - left, bottom - top
    vmax = max_value if max_value else max(float(v) for _, v in items)
    vmax = float(vmax) or 1.0
    # gridlines
    for step in range(5):
        y = bottom - plot_h * step / 4
        draw.line([left, y, right, y], fill=GRID, width=1)
        label = f'{vmax * step / 4:g}{suffix}'
        draw.text((left - 52, y - 10), label, font=_font(17), fill=GRAY)
    slot = plot_w / len(items)
    bar_w = max(14, min(72, slot * 0.58))
    for index, (label, value) in enumerate(items):
        value = float(value or 0)
        bar_h = max(2, plot_h * value / vmax)
        x0 = left + slot * index + (slot - bar_w) / 2
        x1, y1 = x0 + bar_w, bottom - bar_h
        draw.rounded_rectangle([x0, y1, x1, bottom], radius=8, fill=RED)
        value_text = f'{value:g}{suffix}'
        text_w = draw.textlength(value_text, font=_font(18, bold=True))
        draw.text((x0 + (bar_w - text_w) / 2, y1 - 28), value_text, font=_font(18, bold=True), fill=WHITE)
        label_text = str(label)[:14]
        label_w = draw.textlength(label_text, font=_font(16))
        draw.text((x0 + (bar_w - label_w) / 2, bottom + 14), label_text, font=_font(16), fill=GRAY)
    draw.text((44, height - 52), 'School Duel City', font=_font(18), fill=GRAY)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()
