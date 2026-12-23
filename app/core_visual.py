from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient, QLinearGradient
from PySide6.QtWidgets import QSizePolicy, QWidget


class HolographicCoreWidget(QWidget):
    """Animated humanoid JARVIS core inspired by the supplied holographic reference."""

    STATES = {
        "ready": ("SYSTEM ONLINE", 0.72),
        "listening": ("LISTENING", 1.0),
        "thinking": ("PROCESSING", 0.88),
        "speaking": ("SPEAKING", 0.96),
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.phase = 0.0
        self.state = "ready"
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)
        self.setMinimumSize(320, 250)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def set_state(self, state: str) -> None:
        if state not in self.STATES:
            state = "ready"
        if self.state != state:
            self.state = state
            self.update()

    def _tick(self) -> None:
        speed = {"ready": 0.55, "listening": 1.35, "thinking": 1.05, "speaking": 1.55}[self.state]
        self.phase = (self.phase + speed) % 360
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        cx, cy = w * 0.5, h * 0.455
        scale = min(w / 650.0, h / 500.0)
        scale = max(0.48, scale)
        pulse = 0.5 + 0.5 * math.sin(math.radians(self.phase * 2.0))
        state_text, intensity = self.STATES[self.state]
        glow_alpha = int((42 + pulse * 34) * intensity)

        # Transparent center lets the dashboard's command-center backdrop show through.
        p.fillRect(self.rect(), QColor(3, 13, 25, 0))

        # Ambient halo behind the reactor.
        halo = QRadialGradient(QPointF(cx, cy), 205 * scale)
        halo.setColorAt(0.0, QColor(15, 196, 224, 52 + glow_alpha))
        halo.setColorAt(0.52, QColor(7, 106, 157, 30))
        halo.setColorAt(1.0, QColor(2, 20, 38, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QRectF(cx - 205*scale, cy - 205*scale, 410*scale, 410*scale))

        # Reactor rings and segmented rotating scan arcs.
        for idx, factor in enumerate((1.0, 0.91, 0.79, 0.68)):
            r = 154 * scale * factor
            alpha = max(35, 145 - idx * 25)
            pen = QPen(QColor(48, 221, 244, alpha), max(0.8, (2.1-idx*0.25)*scale))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx-r, cy-r, 2*r, 2*r))
        p.save()
        p.translate(cx, cy)
        p.rotate(self.phase * 0.7)
        for i in range(48):
            angle = math.radians(i * 7.5)
            r1 = 164 * scale
            r2 = (174 + (8 if i % 4 == 0 else 0)) * scale
            alpha = 190 if i % 4 == 0 else 70
            p.setPen(QPen(QColor(73, 230, 250, alpha), 1.15 * scale))
            p.drawLine(QPointF(math.cos(angle)*r1, math.sin(angle)*r1),
                       QPointF(math.cos(angle)*r2, math.sin(angle)*r2))
        p.restore()

        p.save()
        p.translate(cx, cy)
        p.rotate(-self.phase * 0.42)
        for start, span, width, alpha in ((12, 72, 4.0, 220), (132, 42, 2.2, 155), (224, 54, 2.5, 175)):
            r = 184 * scale
            pen = QPen(QColor(37, 222, 244, alpha), width * scale)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(-r, -r, 2*r, 2*r), start*16, span*16)
        p.restore()

        # Holographic humanoid silhouette: head, neck, torso, arms and legs.
        # The body is deliberately stylized, not a photorealistic person.
        body_y = cy - 5 * scale
        head_r = 18 * scale
        head_y = body_y - 93 * scale + math.sin(math.radians(self.phase*1.1))*2*scale
        body_glow = QRadialGradient(QPointF(cx, body_y-26*scale), 98*scale)
        body_glow.setColorAt(0, QColor(68, 244, 255, 75))
        body_glow.setColorAt(1, QColor(24, 126, 177, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body_glow)
        p.drawEllipse(QRectF(cx-80*scale, body_y-125*scale, 160*scale, 250*scale))

        outline = QPen(QColor(100, 242, 255, 220), 2.0*scale)
        p.setPen(outline)
        p.setBrush(QColor(7, 48, 70, 218))
        p.drawEllipse(QRectF(cx-head_r, head_y-head_r, 2*head_r, 2*head_r))
        # Face visor.
        p.setPen(QPen(QColor(82, 226, 248, 125), 1.0*scale))
        p.drawArc(QRectF(cx-12*scale, head_y-10*scale, 24*scale, 22*scale), 15*16, 150*16)

        # Neck and shoulders/torso silhouette.
        p.setPen(outline)
        p.setBrush(QColor(8, 54, 76, 226))
        neck = QRectF(cx-9*scale, head_y+head_r-1*scale, 18*scale, 19*scale)
        p.drawRoundedRect(neck, 5*scale, 5*scale)
        torso = [
            QPointF(cx-11*scale, head_y+head_r+13*scale),
            QPointF(cx-39*scale, body_y-48*scale),
            QPointF(cx-33*scale, body_y+12*scale),
            QPointF(cx-21*scale, body_y+55*scale),
            QPointF(cx+21*scale, body_y+55*scale),
            QPointF(cx+33*scale, body_y+12*scale),
            QPointF(cx+39*scale, body_y-48*scale),
            QPointF(cx+11*scale, head_y+head_r+13*scale),
        ]
        p.drawPolygon(torso)

        # Arms with articulated joints.
        p.setBrush(QColor(8, 47, 68, 230))
        for side in (-1, 1):
            shoulder = QPointF(cx + side*34*scale, body_y-42*scale)
            elbow = QPointF(cx + side*(54+math.sin(math.radians(self.phase*1.4))*2)*scale, body_y+4*scale)
            wrist = QPointF(cx + side*49*scale, body_y+48*scale)
            p.setPen(QPen(QColor(91, 233, 250, 210), 13*scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(shoulder, elbow)
            p.drawLine(elbow, wrist)
            p.setPen(QPen(QColor(133, 249, 255, 220), 1.3*scale))
            p.setBrush(QColor(8, 69, 89, 245))
            p.drawEllipse(elbow, 5*scale, 5*scale)
            p.drawEllipse(wrist, 4*scale, 4*scale)

        # Chest reactor.
        chest_y = body_y - 9*scale
        chest = QRadialGradient(QPointF(cx, chest_y), 23*scale)
        chest.setColorAt(0, QColor(222, 255, 255, 255))
        chest.setColorAt(0.28, QColor(62, 241, 255, 245))
        chest.setColorAt(1, QColor(13, 145, 194, 0))
        p.setPen(QPen(QColor(126, 250, 255, 235), 1.2*scale))
        p.setBrush(chest)
        p.drawEllipse(QPointF(cx, chest_y), 16*scale, 19*scale)
        p.setPen(QPen(QColor(189, 255, 255, 220), 1.0*scale))
        p.drawLine(QPointF(cx, chest_y-8*scale), QPointF(cx, chest_y+8*scale))

        # Legs, knees and feet.
        hip_y = body_y + 52*scale
        for side in (-1, 1):
            hip = QPointF(cx + side*13*scale, hip_y)
            knee = QPointF(cx + side*17*scale, body_y+104*scale)
            ankle = QPointF(cx + side*20*scale, body_y+145*scale)
            p.setPen(QPen(QColor(79, 218, 241, 225), 15*scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(hip, knee)
            p.drawLine(knee, ankle)
            p.setPen(QPen(QColor(139, 247, 255, 220), 1.2*scale))
            p.setBrush(QColor(8, 52, 74, 240))
            p.drawEllipse(knee, 5*scale, 5*scale)
            p.drawLine(ankle, QPointF(ankle.x()+side*9*scale, ankle.y()+5*scale))

        # Energy platform beneath the android.
        platform_y = cy + 163*scale
        p.save()
        p.translate(cx, platform_y)
        p.rotate(-5)
        for i, (rx, ry, alpha) in enumerate(((156, 25, 205), (139, 19, 170), (116, 13, 135), (91, 8, 100))):
            pen = QPen(QColor(41, 218, 244, max(28, alpha + int(22*pulse))), (2.0 if i == 0 else 1.0)*scale)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(-rx*scale, -ry*scale, 2*rx*scale, 2*ry*scale))
        p.restore()

        # Light beams and floating data particles.
        p.setPen(QPen(QColor(65, 225, 248, 58), 1.0*scale))
        for i in range(14):
            angle = math.radians(i*25.7 + self.phase*0.32)
            x1 = cx + math.cos(angle)*178*scale
            y1 = cy + math.sin(angle)*178*scale
            x2 = cx + math.cos(angle)*194*scale
            y2 = cy + math.sin(angle)*194*scale
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(100, 238, 255, int(75+130*pulse)))
            p.drawEllipse(QPointF(x2, y2), 1.7*scale, 1.7*scale)
            p.setPen(QPen(QColor(65, 225, 248, 58), 1.0*scale))

        # Labels.
        p.setPen(QColor("#8df5ff"))
        p.setFont(QFont("Arial", max(7, int(8*scale)), QFont.Weight.Bold))
        p.drawText(QRectF(8, h-25*scale, w-16, 14*scale), Qt.AlignmentFlag.AlignHCenter, "J A R V I S   /   HOLOGRAPHIC CORE")
        p.setPen(QColor(91, 226, 243, 220))
        p.setFont(QFont("Arial", max(7, int(7*scale)), QFont.Weight.DemiBold))
        p.drawText(QRectF(8, 8, w-16, 14*scale), Qt.AlignmentFlag.AlignHCenter, state_text)
        p.end()
