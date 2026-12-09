"""Generate multi-resolution Windows ICO icon and startup splash banner for QQ 表情管家."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def _load_master_icon(master_path: Path) -> Image.Image:
    """Load the 1024x1024 Option-1 flagship squircle PNG and trim excess outer canvas for crisp taskbar fill."""
    with Image.open(master_path) as raw:
        im = raw.convert("RGBA")
        w, h = im.size
        # Trim outer transparent padding gently (~4.5% per side) so 16px-256px taskbar icons match Win11 optical size
        pad = int(round(min(w, h) * 0.045))
        if w - 2 * pad >= 128 and h - 2 * pad >= 128:
            im = im.crop((pad, pad, w - pad, h - pad))
        return im.copy()


def generate_app_icon(out_path: Path, master_path: Path | None = None) -> Path:
    """Save multi-resolution lossless ICO (16..256px) from flagship master PNG."""
    root = Path(__file__).resolve().parent.parent
    src = master_path if master_path is not None else (root / "assets" / "app_icon_master.png")
    if not src.is_file():
        raise FileNotFoundError(f"Master icon PNG not found: {src}")

    master = _load_master_icon(src)
    base_256 = master.resize((256, 256), Image.Resampling.LANCZOS)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base_256.save(out_path, format="ICO", sizes=sizes)
    return out_path


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        p = Path(candidate)
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_splash_image(out_path: Path, master_path: Path | None = None) -> Path:
    """Generate a modern 440x154 dark splash card featuring the Option-1 flagship icon."""
    root = Path(__file__).resolve().parent.parent
    src = master_path if master_path is not None else (root / "assets" / "app_icon_master.png")

    w, h = 440, 154
    img = Image.new("RGBA", (w, h), (15, 20, 38, 255))
    draw = ImageDraw.Draw(img)

    # Subtle cyan -> indigo -> magenta top accent strip + clean outer hairline
    for x in range(2, w - 2):
        t = (x - 2) / float(max(1, w - 5))
        if t < 0.5:
            u = t * 2.0
            r = int(28 + u * (73 - 28))
            g = int(242 + u * (96 - 242))
            b = int(255)
        else:
            u = (t - 0.5) * 2.0
            r = int(73 + u * (245 - 73))
            g = int(96 + u * (158 - 96))
            b = int(255 + u * (11 - 255))
        draw.line([(x, 2), (x, 5)], fill=(r, g, b, 255))
    draw.rectangle([0, 0, w - 1, h - 1], outline=(56, 82, 158, 255), width=2)

    if src.is_file():
        emblem = _load_master_icon(src).resize((86, 86), Image.Resampling.LANCZOS)
        img.paste(emblem, (28, (h - 86) // 2 + 2), emblem)

    title_font = _load_cjk_font(24)
    sub_font = _load_cjk_font(14)
    draw.text((132, 44), "QQ 表情管家", font=title_font, fill=(248, 250, 252, 255))
    draw.text((132, 84), "正在启动工作台，请稍候...", font=sub_font, fill=(148, 163, 184, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG")
    return out_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    icon_target = root / "assets" / "app_icon.ico"
    splash_target = root / "assets" / "splash.png"
    generate_app_icon(icon_target)
    generate_splash_image(splash_target)
    print(f"Generated icon: {icon_target}")
    print(f"Generated splash: {splash_target}")
