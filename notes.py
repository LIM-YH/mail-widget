"""스티커 메모: 바탕화면에 붙는 메모 창 (Windows 스티커 메모처럼). 내용·색·위치·크기는 자동 저장
- 위쪽 막대를 끌어 이동, 오른쪽 아래 모서리로 크기 조절
- ＋ 새 메모 / 🎨 색 / 📌 항상 위 / 🗑 삭제 / – 숨기기
- Ctrl+B 굵게, Ctrl+I 기울임, Ctrl+U 밑줄, Ctrl+Shift+L 글머리 기호"""
import json, time, uuid
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QFont, QKeySequence, QShortcut, QTextCharFormat, QTextListFormat
from ui_parts import confirm
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QSizeGrip,
                               QTextEdit, QVBoxLayout, QWidget)

COLORS = [("노랑", "#fff7b1"), ("초록", "#d6f5c3"), ("분홍", "#ffd6e7"), ("보라", "#e5d9ff"), ("파랑", "#d3ecff"),
          ("회색", "#ececec")]


def _darker(hexcol, f=0.92):
    c = hexcol.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % (int(r * f), int(g * f), int(b * f))


class StickyNote(QWidget):
    def __init__(self, mgr, note):
        super().__init__(None)
        self.mgr, self.note, self._drag = mgr, note, None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool
                            | (Qt.WindowStaysOnTopHint if note.get("top") else Qt.Widget))
        self.bar = QWidget(objectName="bar")
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(6, 2, 4, 2)
        self.title = QLabel(time.strftime("%m/%d", time.localtime(note.get("ts", time.time()))))
        bl.addWidget(self.title)
        bl.addStretch()
        btns = (("＋", "새 메모", lambda: mgr.new(self)), ("🎨", "색 바꾸기", self._color_menu),
                ("📌", "항상 위", self._toggle_top), ("🗑", "메모 삭제", lambda: mgr.delete(self)),
                ("–", "숨기기 (위젯 우클릭 → 메모 모두 보이기로 다시 열기)", lambda: mgr.hide(self)))
        for text, tip, fn in btns:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFixedSize(24, 22)
            b.clicked.connect(lambda *_, f=fn: f())
            bl.addWidget(b)
            if text == "📌":
                self.btn_top = b
        self.edit = QTextEdit(placeholderText="메모를 입력하세요…")
        self.edit.setAcceptRichText(True)
        self.edit.setHtml(note.get("html", ""))
        f = QFont(mgr.font_family, note.get("size", 11))
        self.edit.document().setDefaultFont(f)
        self.edit.textChanged.connect(lambda: mgr.changed(self))
        grip_row = QHBoxLayout()
        grip_row.addStretch()
        grip_row.addWidget(QSizeGrip(self))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.bar)
        lay.addWidget(self.edit, 1)
        lay.addLayout(grip_row)
        for key, fn in (("Ctrl+B", self._bold), ("Ctrl+I", self._italic), ("Ctrl+U", self._under),
                        ("Ctrl+Shift+L", self._bullet), ("Ctrl+=", lambda: self._zoom(1)), ("Ctrl+-", lambda: self._zoom(-1))):
            QShortcut(QKeySequence(key), self.edit, activated=fn)
        self.bar.installEventFilter(self)
        self.title.installEventFilter(self)
        self._paint()
        g = note.get("geom") or [200, 200, 260, 260]
        self.setGeometry(*g)

    # ----- 모양 -----
    def _paint(self):
        c = self.note.get("color", COLORS[0][1])
        self.setStyleSheet(
            f"QWidget {{ background: {c}; color: #222; }}"
            f"#bar {{ background: {_darker(c)}; }}"
            f"QPushButton {{ background: transparent; border: none; font-size: 11pt; }}"
            f"QPushButton:hover {{ background: {_darker(c, 0.82)}; border-radius: 4px; }}"
            f"QTextEdit {{ border: none; padding: 6px; selection-background-color: {_darker(c, 0.7)}; }}"
            f"QLabel {{ color: #555; font-size: 9pt; background: transparent; }}"
            "QMenu { background: #fff; color: #222; border: 1px solid #999; }"
            "QMenu::item:selected { background: #e8eef7; }")
        self.btn_top.setText("📍" if self.note.get("top") else "📌")

    def _color_menu(self):
        m = QMenu(self)
        for name, col in COLORS:
            a = QAction(f"■ {name}", m)
            a.triggered.connect(lambda *_, c=col: (self.note.__setitem__("color", c), self._paint(), self.mgr.save()))
            m.addAction(a)
        m.exec(self.mapToGlobal(QPoint(self.width() - 120, 28)))

    def _toggle_top(self):
        self.note["top"] = not self.note.get("top")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.note["top"])
        self.show()
        self._paint()
        self.mgr.save()

    # ----- 서식 -----
    def _fmt(self, fn):
        cur = self.edit.textCursor()
        f = QTextCharFormat()
        fn(f, cur.charFormat())
        cur.mergeCharFormat(f)
        self.edit.mergeCurrentCharFormat(f)

    def _bold(self):
        self._fmt(lambda f, c: f.setFontWeight(QFont.Normal if c.fontWeight() > QFont.Normal else QFont.Bold))

    def _italic(self):
        self._fmt(lambda f, c: f.setFontItalic(not c.fontItalic()))

    def _under(self):
        self._fmt(lambda f, c: f.setFontUnderline(not c.fontUnderline()))

    def _bullet(self):
        cur = self.edit.textCursor()
        lst = cur.currentList()
        if lst:
            blk = cur.blockFormat()
            lst.remove(cur.block())
            blk.setIndent(0)
            cur.setBlockFormat(blk)
        else:
            cur.createList(QTextListFormat.ListDisc)

    def _zoom(self, d):
        self.note["size"] = max(8, min(32, self.note.get("size", 11) + d))
        self.edit.document().setDefaultFont(QFont(self.mgr.font_family, self.note["size"]))
        self.mgr.save()

    # ----- 이동·크기 -----
    def eventFilter(self, obj, e):
        t = e.type()
        if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            return True
        if t == QEvent.MouseMove and self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)
            return True
        if t == QEvent.MouseButtonRelease and self._drag is not None:
            self._drag = None
            self.mgr.save()
            return True
        return False

    def moveEvent(self, e):
        super().moveEvent(e)
        self.mgr.save_later()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.mgr.save_later()

    def to_dict(self):
        g = self.geometry()
        return dict(self.note, html=self.edit.toHtml(), geom=[g.x(), g.y(), g.width(), g.height()],
                    plain=self.edit.toPlainText()[:200])


class NoteManager:
    def __init__(self, path, font_family="Malgun Gothic", on_change=None):
        self.path, self.font_family, self.on_change = Path(path), font_family, on_change
        self.notes = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []
        self.wins = {}
        self.timer = QTimer(singleShot=True, interval=700)
        self.timer.timeout.connect(self.save)

    def open_all(self, only_visible=True):
        for n in self.notes:
            if not only_visible:
                n["visible"] = True
            if n.get("visible", True):
                self._win(n).show()
        self.save()

    def _win(self, n):
        if n["id"] not in self.wins:
            self.wins[n["id"]] = StickyNote(self, n)
        return self.wins[n["id"]]

    def new(self, near=None):
        if near is not None:
            g = near.geometry()
            geom = [g.x() + 30, g.y() + 30, g.width(), g.height()]
        else:
            a = QApplication.primaryScreen().availableGeometry()
            k = len(self.notes) % 8
            geom = [a.center().x() - 130 + k * 24, a.center().y() - 130 + k * 24, 260, 260]
        n = {"id": uuid.uuid4().hex, "color": near.note.get("color") if near else COLORS[0][1], "geom": geom,
             "html": "", "visible": True, "ts": time.time(), "size": 11}
        self.notes.append(n)
        w = self._win(n)
        w.show()
        w.raise_()
        w.activateWindow()
        w.edit.setFocus()
        self.save()

    def delete(self, w):
        self.delete_id(w.note["id"])

    def delete_id(self, nid):
        n = next((x for x in self.notes if x["id"] == nid), None)
        if n is None:
            return
        w = self.wins.get(nid)
        text = w.edit.toPlainText() if w else n.get("plain", "")
        if text.strip() and not confirm("메모 삭제", "이 메모를 삭제할까요?"):
            return
        self.notes = [x for x in self.notes if x["id"] != nid]
        if (w := self.wins.pop(nid, None)) is not None:
            w.close()
            w.deleteLater()
        self.save()

    def focus(self, nid):
        """스티커로 꺼내서 앞으로"""
        n = next((x for x in self.notes if x["id"] == nid), None)
        if n is None:
            return
        n["visible"] = True
        w = self._win(n)
        w.show()
        w.raise_()
        w.activateWindow()
        self.save()

    def set_html(self, nid, html, plain):
        """위젯의 메모 탭에서 고친 내용 -> 스티커에도 반영"""
        n = next((x for x in self.notes if x["id"] == nid), None)
        if n is None:
            return
        n["html"], n["plain"] = html, plain[:200]
        w = self.wins.get(nid)
        if w is not None and not w.edit.hasFocus():
            w.edit.blockSignals(True)
            w.edit.setHtml(html)
            w.edit.blockSignals(False)
            w.note = n
        self.save_later(notify=False)

    def hide(self, w):
        i = next(i for i, n in enumerate(self.notes) if n["id"] == w.note["id"])
        self.notes[i] = w.note = dict(w.to_dict(), visible=False)  # 숨기기 직전 내용까지 저장
        w.hide()
        self.save()

    def changed(self, w):
        self._changed_id = w.note["id"]
        self.save_later()

    def save_later(self, notify=True):
        self._notify = notify
        self.timer.start()

    def save(self):
        for i, n in enumerate(self.notes):
            w = self.wins.get(n["id"])
            if w is not None and w.isVisible():
                self.notes[i] = w.note = w.to_dict()
        self.path.write_text(json.dumps(self.notes, ensure_ascii=False), encoding="utf-8")
        if self.on_change and getattr(self, "_notify", True):
            self.on_change(getattr(self, "_changed_id", None))
        self._notify, self._changed_id = True, None

    def set_visible(self, on):
        for w in self.wins.values():
            w.setVisible(on and w.note.get("visible", True))
