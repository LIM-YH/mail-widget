"""위젯 부품: 테마, 앱 아이콘, 핀 버튼, 시계(아날로그/디지털), 미니 달력, 탭"""
import math

import threading

from PySide6.QtCore import QDate, QObject, QPointF, QRectF, Qt, QTime, Signal
from PySide6.QtGui import (QColor, QConicalGradient, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QSizeGrip,
                               QStackedWidget, QTabBar, QVBoxLayout, QWidget)

ACCENT = "#5aa9ff"
SUN, SAT = "#ff6b6b", "#5aa9ff"
WEEK = "월화수목금토일"  # QDate.dayOfWeek(): 월=1 ... 일=7
THEMES = {"dark": {"text_color": "#e6e6e6", "bg_color": "#181a20"},
          "light": {"text_color": "#1f2328", "bg_color": "#f7f8fa"}}


def is_light(s):
    return QColor(s["bg_color"]).lightness() > 128


def palette(s):
    """배경 밝기에 맞춘 강조색"""
    if is_light(s):
        return {"green": "#1a8f45", "orange": "#c26a00", "red": "#d93025", "low": "#8a8a8a", "accent": "#1a73e8"}
    return {"green": "#7bd88f", "orange": "#ffb84d", "red": "#ff6b6b", "low": "#8a8a8a", "accent": ACCENT}


def dim(color, alpha=150):
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def size_n(s):
    """달력·시계 기준 크기: 창 크기에 맞춘 값(_n) 또는 설정값"""
    return int(s.get("_n") or s["clock_size"]) if s.get("auto_scale", True) else int(s["clock_size"])


class Job(QObject):
    """오래 걸리는 일(메일 열기·보내기·로그인)을 뒤에서 실행하고 결과를 화면 쪽으로 전달"""
    done = Signal(object)
    failed = Signal(str)
    _alive = set()

    def __init__(self, fn, on_done=None, on_fail=None):
        super().__init__()
        Job._alive.add(self)
        if on_done:
            self.done.connect(on_done, Qt.QueuedConnection)
        if on_fail:
            self.failed.connect(on_fail, Qt.QueuedConnection)
        self.done.connect(lambda *_: Job._alive.discard(self), Qt.QueuedConnection)
        self.failed.connect(lambda *_: Job._alive.discard(self), Qt.QueuedConnection)
        threading.Thread(target=self._run, args=(fn,), daemon=True).start()

    def _run(self, fn):
        try:
            self.done.emit(fn())
        except Exception as e:
            self.failed.emit(str(e))


def app_icon(count=0):
    pm = QPixmap(256, 256)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2b6cb0"))
    p.drawRoundedRect(QRectF(16, 16, 224, 224), 48, 48)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(44, 70, 168, 120), 14, 14)
    p.setPen(QPen(QColor("#2b6cb0"), 12, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline(QPolygonF([QPointF(56, 84), QPointF(128, 140), QPointF(200, 84)]))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(SUN))
    if count:  # 안 읽은 메일 수 배지
        p.drawEllipse(QPointF(186, 70), 70, 70)
        f = QFont()
        f.setPixelSize(96 if count < 10 else 76)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(116, 0, 140, 140), Qt.AlignCenter, str(count) if count < 100 else "99")
    else:
        p.drawEllipse(QPointF(204, 62), 30, 30)
    p.end()
    return QIcon(pm)


class PinButton(QAbstractButton):
    """꺼짐: 45도 기울어진 핀 / 켜짐: 0도로 서서 아래로 눌린 핀 + 배경 강조"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.color = QColor("#bbbbbb")
        self.toggled.connect(lambda on: self.setToolTip("항상 위: 켜짐" if on else "항상 위: 꺼짐"))
        self.setToolTip("항상 위: 꺼짐")

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(Qt.NoPen)
        if on:
            p.setBrush(dim(ACCENT, 70))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        elif self.underMouse():
            p.setBrush(dim("#888888", 50))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        col = QColor(ACCENT) if on else self.color
        p.translate(self.width() / 2, self.height() / 2 + (2 if on else 0))  # 켜지면 2px 아래로 눌림
        p.rotate(0 if on else 45)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(-5, -10, 10, 4), 1.5, 1.5)                                       # 머리
        p.drawPolygon(QPolygonF([QPointF(-3, -6), QPointF(3, -6), QPointF(5, 1), QPointF(-5, 1)]))  # 몸통
        p.drawRoundedRect(QRectF(-7, 1, 14, 2.5), 1, 1)                                           # 받침
        p.setPen(QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(0, 3.5), QPointF(0, 11))                                               # 바늘


class LockButton(QAbstractButton):
    """위치·크기 고정: 꺼짐=열린 자물쇠 / 켜짐=잠긴 자물쇠 + 배경 강조"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.color = QColor("#bbbbbb")
        self.toggled.connect(lambda on: self.setToolTip("위치·크기 고정: 켜짐" if on else "위치·크기 고정: 꺼짐"))
        self.setToolTip("위치·크기 고정: 꺼짐")

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(Qt.NoPen)
        if on or self.underMouse():
            p.setBrush(dim(ACCENT, 70) if on else dim("#888888", 50))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        col = QColor(ACCENT) if on else self.color
        cx, cy = self.width() / 2, self.height() / 2 + 3
        path = QPainterPath()  # 고리: 잠기면 몸통에 꽂히고, 풀리면 위로 들려 오른쪽으로 비켜남
        lift, shift = (0, 0) if on else (-3.5, 3.5)
        path.moveTo(cx - 4 + shift, cy - 3 + lift)
        path.lineTo(cx - 4 + shift, cy - 7 + lift)
        path.arcTo(QRectF(cx - 4 + shift, cy - 11 + lift, 8, 8), 180, -180)
        path.lineTo(cx + 4 + shift, cy - 3 + (lift if on else lift - 2))
        p.setPen(QPen(col, 2, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(cx - 6.5, cy - 3, 13, 10), 2, 2)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawEllipse(QPointF(cx, cy + 1.5), 1.6, 1.6)


class Clock(QWidget):
    """클릭하면 아날로그 <-> 디지털 전환 (clock_locked이면 클릭 무시)"""
    toggled = Signal(str)

    def __init__(self, s, parent=None):
        super().__init__(parent)
        self.s, self.n_override = s, None
        self.apply()

    def apply(self):
        locked = self.s.get("clock_locked", False)
        self.setCursor(Qt.ArrowCursor if locked else Qt.PointingHandCursor)
        self.setToolTip("🔒 시계 형식 고정됨 (우클릭 메뉴에서 해제)" if locked else "클릭: 아날로그 / 디지털 전환")
        n = self.n_override or size_n(self.s)  # 떼어낸 창에서는 그 창 크기에 맞춤
        if self.s["clock_mode"] == "analog":
            self.setFixedSize(n, n)
        else:
            self.setFixedSize(int(n * 1.5), int(n * 0.55))
        self.update()

    def toggle(self):
        self.s["clock_mode"] = "digital" if self.s["clock_mode"] == "analog" else "analog"
        self.apply()
        self.toggled.emit(self.s["clock_mode"])

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self.s.get("clock_locked", False):
            self.toggle()
        else:
            e.ignore()  # 고정 상태면 부모로 넘겨서 드래그 이동

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        col, t = QColor(self.s["text_color"]), QTime.currentTime()
        if self.s["clock_mode"] == "analog":
            self._analog(p, t)
        else:
            self._digital(p, col, t)

    def _digital(self, p, col, t):
        w, h = self.width(), self.height()
        f = QFont(self.s["font_family"])
        f.setPixelSize(max(10, int(h * 0.62)))
        f.setBold(True)
        f2 = QFont(f)
        f2.setPixelSize(max(8, int(h * 0.28)))
        f2.setBold(False)
        fm, fm2 = QFontMetrics(f), QFontMetrics(f2)
        w1, w2 = fm.horizontalAdvance("88:88"), fm2.horizontalAdvance(":88")
        x, y = (w - w1 - w2) / 2, (h + fm.capHeight()) / 2
        p.setFont(f)
        p.setPen(col)
        p.drawText(QPointF(x, y), t.toString("HH:mm"))
        p.setFont(f2)
        p.setPen(dim(col, 170))
        p.drawText(QPointF(x + w1 + 2, y), t.toString(":ss"))

    def _analog(self, p, t):
        """고급 아날로그: 금속 베젤 + 그라데이션 문자판 + 바통 인덱스 + 날짜창 + 도피네 바늘(그림자)"""
        light = QColor(self.s["bg_color"]).lightness() > 128
        s = min(self.width(), self.height())
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(s / 210, s / 210)
        p.setPen(Qt.NoPen)
        # 그림자
        sh = QRadialGradient(QPointF(0, 4), 104)
        sh.setColorAt(0.85, QColor(0, 0, 0, 90))
        sh.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(sh)
        p.drawEllipse(QPointF(0, 4), 104, 104)
        # 금속 베젤
        bezel = QConicalGradient(QPointF(0, 0), 45)
        for pos, c in ((0, "#f4f4f4"), (0.2, "#9a9a9a"), (0.45, "#e9e9e9"), (0.7, "#7d7d7d"), (1, "#f4f4f4")):
            bezel.setColorAt(pos, QColor(c))
        p.setBrush(bezel)
        p.drawEllipse(QPointF(0, 0), 100, 100)
        p.setBrush(QColor("#3a3a3a" if not light else "#9a9a9a"))
        p.drawEllipse(QPointF(0, 0), 92, 92)
        # 문자판
        dial = QRadialGradient(QPointF(-25, -30), 130)
        if light:
            dial.setColorAt(0, QColor("#ffffff"))
            dial.setColorAt(1, QColor("#dfe3ea"))
        else:
            dial.setColorAt(0, QColor("#2e3546"))
            dial.setColorAt(1, QColor("#0e1118"))
        p.setBrush(dial)
        p.drawEllipse(QPointF(0, 0), 90, 90)
        ink = QColor("#2a2d34") if light else QColor("#d9c48a")      # 인덱스 색 (다크=샴페인 골드)
        hand_a, hand_b = (QColor("#2a2d34"), QColor("#4a4f5a")) if light else (QColor("#f2f2f2"), QColor("#a9adb5"))
        # 분 눈금
        p.setPen(QPen(dim(ink, 150), 1.2))
        for i in range(60):
            if i % 5:
                a = math.radians(i * 6)
                p.drawLine(QPointF(84 * math.sin(a), -84 * math.cos(a)), QPointF(88 * math.sin(a), -88 * math.cos(a)))
        # 시 인덱스 (12시는 두 줄, 3시는 날짜창)
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        for h in range(12):
            if h == 3:
                continue
            p.save()
            p.rotate(h * 30)
            if h == 0:
                p.drawRoundedRect(QRectF(-6, -86, 4.5, 20), 1.5, 1.5)
                p.drawRoundedRect(QRectF(1.5, -86, 4.5, 20), 1.5, 1.5)
            else:
                p.drawRoundedRect(QRectF(-2.6, -86, 5.2, 16 if h % 3 else 20), 1.5, 1.5)
            p.restore()
        # 날짜창
        p.setBrush(QColor("#ffffff") if not light else QColor("#f4f4f4"))
        p.setPen(QPen(dim(ink, 200), 1))
        p.drawRoundedRect(QRectF(52, -9, 24, 18), 3, 3)
        f = QFont(self.s["font_family"])
        f.setPixelSize(13)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#1b1d22"))
        p.drawText(QRectF(52, -9, 24, 18), Qt.AlignCenter, str(QDate.currentDate().day()))
        # 바늘 (그림자 먼저)
        ha = (t.hour() % 12 + t.minute() / 60) * 30
        ma = (t.minute() + t.second() / 60) * 6
        for dx, alpha in ((2.5, 70), (0, 255)):
            p.save()
            p.translate(dx, dx)
            self._dauphine(p, ha, 50, 7.5, hand_a, hand_b, alpha)
            self._dauphine(p, ma, 76, 6, hand_a, hand_b, alpha)
            p.restore()
        # 초침 (카운터웨이트)
        p.save()
        p.rotate(t.second() * 6)
        red = QColor("#e0443e")
        p.setPen(QPen(red, 1.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(0, 22), QPointF(0, -82))
        p.setPen(Qt.NoPen)
        p.setBrush(red)
        p.drawEllipse(QPointF(0, 16), 3.6, 3.6)
        p.restore()
        # 중심 캡
        cap = QRadialGradient(QPointF(-1, -1), 6)
        cap.setColorAt(0, QColor("#fff3c4"))
        cap.setColorAt(1, QColor("#b8962e"))
        p.setBrush(cap)
        p.drawEllipse(QPointF(0, 0), 5, 5)
        p.setBrush(red)
        p.drawEllipse(QPointF(0, 0), 2, 2)

    @staticmethod
    def _dauphine(p, angle, length, width, ca, cb, alpha):
        """도피네 바늘: 가운데 선을 기준으로 밝은 면/어두운 면 두 톤"""
        p.save()
        p.rotate(angle)
        a, b = QColor(ca), QColor(cb)
        if alpha < 255:
            a = b = QColor(0, 0, 0, alpha)
        p.setPen(Qt.NoPen)
        p.setBrush(a)
        p.drawPolygon(QPolygonF([QPointF(0, 12), QPointF(-width / 2, -length * 0.25), QPointF(0, -length)]))
        p.setBrush(b)
        p.drawPolygon(QPolygonF([QPointF(0, 12), QPointF(width / 2, -length * 0.25), QPointF(0, -length)]))
        p.restore()


class MiniCalendar(QWidget):
    """달력: ◀ ▶ 달 이동(가운데 제목 클릭 시 이번 달), 날짜 클릭=그날 일정, 더블클릭=일정 추가, 일정 있는 날 점 표시"""
    dayClicked = Signal(object)        # QDate 또는 None(선택 해제)
    dayDoubleClicked = Signal(object)

    def __init__(self, s, marks, parent=None):
        super().__init__(parent)
        self.s, self.marks, self.selected, self.n_override = s, marks, None, None
        t = QDate.currentDate()
        self.view = QDate(t.year(), t.month(), 1)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("클릭: 그날 일정 보기 / 더블클릭: 일정 추가 / ◀ ▶: 달 이동")
        self.apply()

    def apply(self):
        n = self.n_override or size_n(self.s)
        self.setFixedSize(int(n * 1.3), int(n * 8 / 7))  # 제목 1줄 + 요일 1줄 + 날짜 6줄
        self.update()

    def _grid(self):
        return self.width() / 7, self.height() / 8, self.view.dayOfWeek() % 7  # 일요일 = 0열

    def _hit(self, pos):
        cw, rh, off = self._grid()
        c, r = int(pos.x() // cw), int(pos.y() // rh)
        if r == 0:
            return "head", c
        if r >= 2:
            d = (r - 2) * 7 + c - off + 1
            if 1 <= d <= self.view.daysInMonth():
                return "day", QDate(self.view.year(), self.view.month(), d)
        return None, None

    def mousePressEvent(self, e):
        kind, v = self._hit(e.position()) if e.button() == Qt.LeftButton else (None, None)
        if kind == "head":
            if v == 0:
                self.view = self.view.addMonths(-1)
            elif v == 6:
                self.view = self.view.addMonths(1)
            else:
                t = QDate.currentDate()
                self.view = QDate(t.year(), t.month(), 1)
            self.update()
        elif kind == "day":
            self.selected = None if self.selected == v else v
            self.update()
            self.dayClicked.emit(self.selected)
        else:
            e.ignore()

    def mouseDoubleClickEvent(self, e):
        kind, v = self._hit(e.position())
        if kind == "day":
            self.selected = v
            self.update()
            self.dayClicked.emit(v)
            self.dayDoubleClicked.emit(v)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        col, today = QColor(self.s["text_color"]), QDate.currentDate()
        cw, rh, off = self._grid()
        f = QFont(self.s["font_family"])
        f.setPixelSize(max(8, int(rh * 0.6)))
        fb = QFont(f)
        fb.setBold(True)
        p.setFont(fb)
        p.setPen(dim(col))
        p.drawText(QRectF(0, 0, cw, rh), Qt.AlignCenter, "◀")
        p.drawText(QRectF(6 * cw, 0, cw, rh), Qt.AlignCenter, "▶")
        p.setPen(col)
        p.drawText(QRectF(cw, 0, 5 * cw, rh), Qt.AlignCenter, f"{self.view.year()}년 {self.view.month()}월")
        for i, c in enumerate("일월화수목금토"):
            p.setPen(QColor(SUN) if i == 0 else QColor(SAT) if i == 6 else dim(col))
            p.drawText(QRectF(i * cw, rh, cw, rh), Qt.AlignCenter, c)
        p.setFont(f)
        marks = self.marks(self.view.year(), self.view.month())
        rad = min(cw, rh) * 0.47
        for d in range(1, self.view.daysInMonth() + 1):
            r, c = divmod(off + d - 1, 7)
            rect = QRectF(c * cw, (r + 2) * rh, cw, rh)
            qd = QDate(self.view.year(), self.view.month(), d)
            is_today = qd == today
            if is_today:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(ACCENT))
                p.drawEllipse(rect.center(), rad, rad)
            if qd == self.selected:
                p.setPen(QPen(QColor("#ffb84d"), 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(rect.center(), rad, rad)
            p.setPen(QColor("white") if is_today else QColor(SUN) if c == 0 else QColor(SAT) if c == 6 else col)
            p.drawText(rect, Qt.AlignCenter, str(d))
            if d in marks:  # 일정 있는 날
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("white") if is_today else QColor("#ffb84d"))
                p.drawEllipse(QPointF(rect.center().x(), rect.bottom() - rh * 0.1), 1.8, 1.8)


class Tabs(QWidget):
    """탭 줄 + 페이지. 탭을 모두 숨겨도 탭 줄 오른쪽 끝 버튼(👁)은 남음"""
    def __init__(self, corner, parent=None):
        super().__init__(parent)
        self.bar = QTabBar(drawBase=False, expanding=False)
        self.stack = QStackedWidget()
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.bar)
        row.addStretch(1)
        row.addWidget(corner)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addLayout(row)
        lay.addWidget(self.stack, 1)
        self.bar.currentChanged.connect(lambda i: i >= 0 and self.stack.setCurrentIndex(i))

    def addTab(self, w, text):
        self.stack.addWidget(w)
        self.bar.addTab(text)

    def setTabText(self, i, t):
        self.bar.setTabText(i, t)

    def setTabVisible(self, i, on):
        self.bar.setTabVisible(i, on)

    def isTabVisible(self, i):
        return self.bar.isTabVisible(i)

    def any_visible(self):
        return any(self.bar.isTabVisible(i) for i in range(self.bar.count()))

    def setCurrentWidget(self, w):
        self.bar.setCurrentIndex(self.stack.indexOf(w))

    def currentIndex(self):
        return self.bar.currentIndex()

    def refresh(self):
        """보이는 탭이 없으면 페이지 영역 숨김, 현재 탭이 숨겨졌으면 보이는 탭으로 이동"""
        on = self.any_visible()
        self.stack.setVisible(on)
        if on and not self.bar.isTabVisible(self.bar.currentIndex()):
            self.bar.setCurrentIndex(next(i for i in range(self.bar.count()) if self.bar.isTabVisible(i)))
        self.stack.setCurrentIndex(max(0, self.bar.currentIndex()))


class Detached(QWidget):
    """위젯에서 떼어낸 영역(달력·시계·메일)을 담는 작은 창. ⤓ 버튼으로 다시 합치기"""
    def __init__(self, title, on_attach, on_change, on_menu):
        super().__init__(None)
        self.on_change, self.on_menu, self._drag = on_change, on_menu, None
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.panel = QFrame(objectName="panel")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSizeConstraint(QLayout.SetNoConstraint)
        root.addWidget(self.panel)
        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(10, 4, 10, 4)
        self.bar = QWidget()
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(title, objectName="status")
        bl.addWidget(self.title, 1)
        b = QPushButton("⤓")
        b.setToolTip("위젯에 다시 합치기")
        b.clicked.connect(lambda *_: on_attach())
        bl.addWidget(b)
        lay.addWidget(self.bar)
        self.body = QVBoxLayout()
        lay.addLayout(self.body, 1)
        self.grip = QSizeGrip(self)
        lay.addWidget(self.grip, 0, Qt.AlignRight)

    def set_flags(self, pinned):
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool
                            | (Qt.WindowStaysOnTopHint if pinned else Qt.WindowStaysOnBottomHint))

    def mousePressEvent(self, e):  # 버튼·목록이 아닌 곳을 끌면 이동
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def moveEvent(self, e):
        super().moveEvent(e)
        self.on_change(self)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.on_change(self)

    def contextMenuEvent(self, e):
        self.on_menu(self.childAt(e.pos()))


def confirm(title, text, parent=None):
    """항상 맨 앞에 뜨는 확인 창 (위젯이 바탕화면 쪽에 깔려 있어도 다른 창 뒤로 숨지 않음). 예 -> True"""
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No, parent)
    box.button(QMessageBox.Yes).setText("예")
    box.button(QMessageBox.No).setText("아니요")
    box.setDefaultButton(QMessageBox.Yes)
    box.setWindowIcon(app_icon())
    box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    box.show()
    box.raise_()
    box.activateWindow()
    return box.exec() == QMessageBox.Yes
