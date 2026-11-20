"""Génère l'icône de l'application (installer/meetrec.ico) avec Qt."""
from pathlib import Path

from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

app = QGuiApplication([])
size = 256
image = QImage(size, size, QImage.Format.Format_ARGB32)
image.fill(QColor(0, 0, 0, 0))
p = QPainter(image)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.setPen(QColor(0, 0, 0, 0))
p.setBrush(QColor("#1e1f24"))
p.drawEllipse(8, 8, size - 16, size - 16)
p.setBrush(QColor("#ff5a5f"))
p.drawEllipse(72, 72, size - 144, size - 144)
p.end()
out = Path(__file__).with_name("meetrec.ico")
print("icône écrite" if image.save(str(out), "ICO") else "échec de l'écriture de l'icône", out)
