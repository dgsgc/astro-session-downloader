"""The MSIX package's pictures, from the Mac app's icon.

    iconutil -c iconset -o /tmp/AppIcon.iconset ../mac/Resources/AppIcon.icns
    python3 make_msix_assets.py /tmp/AppIcon.iconset/icon_512x512@2x.png     (needs Pillow)

Only needed when the icon changes; the results are committed. Same sizes as Astro Plan Sender's.
"""
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
icon = Image.open(sys.argv[1]).convert("RGBA")


def sized(n):
    return icon.resize((n, n), Image.LANCZOS)


assets = HERE / "msix" / "Assets"
assets.mkdir(parents=True, exist_ok=True)
for name, n in [("Square44x44Logo", 44), ("Square44x44Logo.targetsize-44_altform-unplated", 44),
                ("Square150x150Logo", 150), ("StoreLogo", 50)]:
    sized(n).save(assets / f"{name}.png")
wide = Image.new("RGBA", (310, 150), (0, 0, 0, 0))
small = sized(110)
wide.paste(small, (100, 20), small)
wide.save(assets / "Wide310x150Logo.png")
print("wrote", len(list(assets.glob("*.png"))), "MSIX pictures")
