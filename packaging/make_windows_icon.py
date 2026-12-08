"""The Windows icon of Chrono Mail, made from art/chrono-mail.svg at every Windows build (G-51): one PNG per size in one
.ico, as Windows reads it since Vista. packaging/build_windows.ps1 runs it; by hand:

    QT_QPA_PLATFORM=offscreen .venv/bin/python packaging/make_windows_icon.py art/chrono-mail.svg chrono-mail.ico
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QGuiApplication, QImage, QImageWriter, QPainter
from PySide6.QtSvg import QSvgRenderer

# --- Version ------------------------------------------------------------
__version__ = "make_windows_icon.py 5.1.677"

# --- Version history ----------------------------------------------------
# v5.1.677: Initial: the Windows icon made from art/chrono-mail.svg at every build (G-51)

SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)


def png_of(renderer: QSvgRenderer, size: int) -> bytes:
    """The picture drawn at this size on a transparent square, as PNG."""
    image = QImage(QSize(size, size), QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not QImageWriter(buffer, QByteArray(b"PNG")).write(image):
        raise RuntimeError(f"the {size} pixel picture could not be made")
    buffer.close()
    return bytes(data.data())


def ico_of(source: Path) -> bytes:
    """The .ico of the SVG file, every size of SIZES (256 is written as 0, as the format wants)."""
    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise ValueError(f"{source} is not a usable SVG file")
    pictures = [(size, png_of(renderer, size)) for size in SIZES]
    head = struct.pack("<HHH", 0, 1, len(pictures))
    offset = len(head) + 16 * len(pictures)
    entries = b""
    body = b""
    for size, data in pictures:
        side = size if size < 256 else 0
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        body += data
        offset += len(data)
    return head + entries + body


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print("usage: make_windows_icon.py <source.svg> <target.ico>", file=sys.stderr)
        return 2
    _application = QGuiApplication.instance() or QGuiApplication([sys.argv[0]])  # drawing needs one; kept until the end
    source, target = Path(arguments[0]), Path(arguments[1])
    data = ico_of(source)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(target)
    print(f"{target}: sizes {', '.join(str(size) for size in SIZES)}, {len(data)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
