# SPDX-License-Identifier: GPL-3.0-or-later
"""Icon helpers with graceful vector fallbacks for headless or bare environments."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygon,
)

_ICON_CACHE: dict[str, QIcon] = {}


def _create_fallback_icon(name: str) -> QIcon:
    """Render a clean 24x24 vector icon when the system theme lacks one."""
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if name in ("list-add", "add"):
        pen = QPen(QColor(46, 125, 50), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(12, 5, 12, 19)
        painter.drawLine(5, 12, 19, 12)
    elif name in ("edit-delete", "trash"):
        pen = QPen(QColor(198, 40, 40), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawRect(7, 8, 10, 11)
        painter.drawLine(5, 8, 19, 8)
        painter.drawLine(9, 5, 15, 5)
        painter.drawLine(10, 11, 10, 16)
        painter.drawLine(14, 11, 14, 16)
    elif name in ("view-refresh", "refresh"):
        pen = QPen(QColor(25, 118, 210), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(4, 4, 16, 16, 45 * 16, 270 * 16)
        # Arrow tip
        painter.drawLine(16, 4, 20, 7)
        painter.drawLine(15, 10, 20, 7)
    elif name in ("weather-clear", "light-mode"):
        painter.setPen(QPen(QColor(245, 124, 0), 2.0))
        painter.setBrush(QColor(255, 183, 77))
        painter.drawEllipse(7, 7, 10, 10)
    elif name in ("weather-clear-night", "dark-mode"):
        painter.setPen(QPen(QColor(126, 87, 194), 2.0))
        painter.setBrush(QColor(149, 117, 205))
        painter.drawEllipse(6, 6, 12, 12)
    elif name in ("computer", "system"):
        painter.setPen(QPen(QColor(100, 116, 139), 2.0))
        painter.drawRect(5, 5, 14, 10)
        painter.drawLine(9, 18, 15, 18)
        painter.drawLine(12, 15, 12, 18)
    elif name == "status_success":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(46, 125, 50))
        painter.drawEllipse(6, 6, 12, 12)
    elif name == "status_error":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(198, 40, 40))
        painter.drawEllipse(6, 6, 12, 12)
    elif name == "status_running":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(25, 118, 210))
        painter.drawEllipse(6, 6, 12, 12)
    elif name in ("document-edit", "edit"):
        pen = QPen(QColor(2, 136, 209), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(5, 19, 9, 19)
        painter.drawLine(7, 17, 16, 8)
        painter.drawLine(14, 6, 18, 10)
    elif name in ("folder", "folder-open"):
        painter.setPen(QPen(QColor(217, 119, 6), 1.5))
        painter.setBrush(QColor(245, 158, 11))
        painter.drawRect(4, 8, 16, 11)
        painter.drawRect(4, 6, 8, 3)
    elif name in ("folder-remote", "network-server"):
        painter.setPen(QPen(QColor(14, 116, 144), 1.5))
        painter.setBrush(QColor(6, 182, 212))
        painter.drawRect(4, 9, 16, 10)
        painter.drawLine(12, 4, 12, 8)
        painter.drawEllipse(10, 2, 4, 4)
    elif name in ("go-up", "up"):
        pen = QPen(QColor(71, 85, 105), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(12, 6, 12, 18)
        painter.drawLine(7, 11, 12, 6)
        painter.drawLine(17, 11, 12, 6)
    elif name in ("folder-new", "folder-add"):
        painter.setPen(QPen(QColor(217, 119, 6), 1.5))
        painter.setBrush(QColor(245, 158, 11))
        painter.drawRect(4, 8, 12, 11)
        painter.drawRect(4, 6, 7, 3)
        pen_plus = QPen(QColor(46, 125, 50), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_plus)
        painter.drawLine(18, 14, 18, 20)
        painter.drawLine(15, 17, 21, 17)
    elif name in ("preferences-other", "configure", "settings"):
        pen = QPen(QColor(100, 116, 139), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawEllipse(7, 7, 10, 10)
        # Sliders / notches
        painter.drawLine(12, 3, 12, 6)
        painter.drawLine(12, 18, 12, 21)
        painter.drawLine(3, 12, 6, 12)
        painter.drawLine(18, 12, 21, 12)
    elif name in ("edit-copy", "copy"):
        pen = QPen(QColor(71, 85, 105), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawRect(8, 8, 11, 12)
        painter.drawLine(5, 16, 5, 5)
        painter.drawLine(5, 5, 15, 5)
    elif name in ("media-playback-start", "play", "sync-start"):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(46, 125, 50))
        triangle = QPolygon([QPoint(7, 5), QPoint(19, 12), QPoint(7, 19)])
        painter.drawPolygon(triangle)
    elif name in ("media-playback-stop", "process-stop", "stop"):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(198, 40, 40))
        painter.drawRect(6, 6, 12, 12)
    elif name in ("document-open-recent", "history", "appointment-new"):
        # Clock / history icon
        pen = QPen(QColor(100, 116, 139), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawEllipse(4, 4, 16, 16)
        painter.drawLine(12, 8, 12, 12)
        painter.drawLine(12, 12, 16, 12)
    elif name in ("emblem-important", "conflict", "dialog-warning"):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(245, 124, 0))
        triangle = QPolygon([QPoint(12, 4), QPoint(21, 20), QPoint(3, 20)])
        painter.drawPolygon(triangle)
        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.drawLine(12, 10, 12, 14)
        painter.drawPoint(12, 17)
    elif name in ("document-save", "save", "export"):
        pen = QPen(QColor(30, 136, 229), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawRect(5, 5, 14, 14)
        painter.drawLine(8, 5, 8, 9)
        painter.drawLine(16, 5, 16, 9)
        painter.drawLine(8, 14, 16, 14)
    elif name in ("edit-clear", "clear"):
        pen = QPen(QColor(211, 47, 47), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(6, 6, 18, 18)
        painter.drawLine(18, 6, 6, 18)
    elif name in ("dialog-information", "info"):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(25, 118, 210))
        painter.drawEllipse(5, 5, 14, 14)
        painter.setPen(QPen(QColor(255, 255, 255), 2.0))
        painter.drawPoint(12, 8)
        painter.drawLine(12, 11, 12, 16)
    elif name in ("emblem-favorite", "support", "heart"):
        path = QPainterPath()
        path.moveTo(12, 18.5)
        path.cubicTo(6.5, 14.8, 4.5, 11.2, 4.5, 8.6)
        path.cubicTo(4.5, 6.4, 6.2, 5.0, 8.2, 5.0)
        path.cubicTo(9.8, 5.0, 11.2, 5.9, 12.0, 7.2)
        path.cubicTo(12.8, 5.9, 14.2, 5.0, 15.8, 5.0)
        path.cubicTo(17.8, 5.0, 19.5, 6.4, 19.5, 8.6)
        path.cubicTo(19.5, 11.2, 17.5, 14.8, 12.0, 18.5)
        painter.setPen(
            QPen(QColor(190, 18, 60), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        painter.setBrush(QColor(225, 29, 72, 40))
        painter.drawPath(path)
    elif name == "status_cancelled":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(239, 108, 0))
        painter.drawEllipse(6, 6, 12, 12)
    elif name == "status_never_run":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(158, 158, 158))
        painter.drawEllipse(7, 7, 10, 10)
    else:
        # Generic dot
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(120, 120, 120))
        painter.drawEllipse(7, 7, 10, 10)

    painter.end()
    return QIcon(pixmap)


def get_icon(name: str) -> QIcon:
    """Return a themed icon with an automatic fallback."""
    if name in _ICON_CACHE:
        return _ICON_CACHE[name]

    icon = QIcon.fromTheme(name)
    if icon.isNull():
        icon = _create_fallback_icon(name)

    _ICON_CACHE[name] = icon
    return icon


def get_app_icon(badge: str | None = None) -> QIcon:
    """Return the Pontis application icon rendered with QPainter (no QtSvg needed).

    ``badge`` may be ``None``, ``"watching"`` (green status dot), or
    ``"syncing"`` (amber status dot).
    """
    cache_key = f"__pontis_app__:{badge or ''}"
    if cache_key in _ICON_CACHE:
        return _ICON_CACHE[cache_key]

    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Rounded square background with blue gradient matching packaging SVG
    grad = QLinearGradient(0.0, 0.0, float(size), float(size))
    grad.setColorAt(0.0, QColor("#1d4ed8"))
    grad.setColorAt(1.0, QColor("#0284c7"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(grad)
    painter.drawRoundedRect(QRectF(3.0, 3.0, 58.0, 58.0), 13.0, 13.0)

    # Subtle inner highlight border
    painter.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(4.5, 4.5, 55.0, 55.0), 11.5, 11.5)

    # Left local folder glyph
    folder = QPainterPath()
    folder.moveTo(11.0, 36.0)
    folder.lineTo(19.0, 36.0)
    folder.lineTo(21.0, 38.0)
    folder.lineTo(28.0, 38.0)
    folder.lineTo(28.0, 49.0)
    folder.lineTo(11.0, 49.0)
    folder.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(248, 250, 252, 245))
    painter.drawPath(folder)

    # Right cloud glyph
    cloud = QPainterPath()
    cloud.addEllipse(QRectF(34.0, 39.0, 10.0, 10.0))
    cloud.addEllipse(QRectF(38.5, 34.0, 13.0, 13.0))
    cloud.addEllipse(QRectF(46.0, 39.0, 9.0, 10.0))
    cloud.addRect(QRectF(38.0, 42.0, 13.0, 7.0))
    painter.drawPath(cloud)

    # Stylised bridge arch connecting folder and cloud
    arch_grad = QLinearGradient(17.0, 0.0, 47.0, 0.0)
    arch_grad.setColorAt(0.0, QColor("#e0f2fe"))
    arch_grad.setColorAt(1.0, QColor("#ffffff"))
    arch = QPainterPath()
    arch.moveTo(17.5, 30.0)
    arch.cubicTo(22.0, 17.0, 42.0, 17.0, 46.5, 30.0)
    painter.setPen(QPen(arch_grad, 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(arch)

    # Bidirectional sync arrows inside bridge
    painter.setPen(QPen(QColor("#bae6fd"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(26.0, 25.5), QPointF(38.0, 25.5))
    painter.drawLine(QPointF(35.0, 22.5), QPointF(38.5, 25.5))
    painter.drawLine(QPointF(35.0, 28.5), QPointF(38.5, 25.5))

    painter.setPen(QPen(QColor("#ffffff"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(38.0, 30.5), QPointF(26.0, 30.5))
    painter.drawLine(QPointF(29.0, 27.5), QPointF(25.5, 30.5))
    painter.drawLine(QPointF(29.0, 33.5), QPointF(25.5, 30.5))

    # Optional status badge on bottom-right corner
    if badge == "watching":
        badge_color = QColor("#22c55e")
    elif badge == "syncing":
        badge_color = QColor("#f59e0b")
    else:
        badge_color = None

    if badge_color is not None:
        painter.setPen(QPen(QColor("#ffffff"), 2.5))
        painter.setBrush(badge_color)
        painter.drawEllipse(QRectF(42.0, 42.0, 18.0, 18.0))

    painter.end()
    icon = QIcon(pixmap)
    _ICON_CACHE[cache_key] = icon
    return icon
