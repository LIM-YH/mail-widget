import json, re, sys, threading, time, webbrowser
from datetime import datetime
from email.utils import parseaddr
from html import escape

from PySide6.QtCore import QDate, QEvent, QObject, QPoint, QProcess, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QFontMetrics
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QSizeGrip, QSystemTrayIcon, QTextBrowser, QTextEdit,
                               QVBoxLayout, QWidget)

from ai_panel import AIPanel, draft_reply
from mail_view import ComposeDialog, MailViewer  # 웹 엔진은 QApplication보다 먼저 불러와야 함

from dialogs import AccountDialog, AISetupDialog, EventDialog, SettingsDialog
from engines import make_engine
import mail_sources
from mail_sources import friendly_error, make_client, make_clients
from paths import VERSION, data, load_config, save_config
from schedule import ScheduleStore, guess_date
from notes import NoteManager
import updater
from summarizer import PRIO_ORDER, Summarizer, is_noise
from ui_parts import (THEMES, WEEK, Clock, Detached, Job, confirm, LockButton, MiniCalendar, PinButton, Tabs, app_icon, dim,
                      is_light, palette, size_n)

CFG = load_config()
SETTINGS = data("settings.json")
APP_KEY = "mail-summary-widget"
ICON = {"urgent": "🔴", "important": "🟠", "normal": "⚪", "low": "·"}
EDGE = 6  # 창 테두리에서 이 픽셀 안쪽을 잡으면 크기 조절
CONTACTS_TTL = 6 * 3600  # 주고받은 사람 목록은 6시간마다 갱신
SNAP = 10  # 화면 가장자리 자석 거리(px)
# 보기 설정: (키, 이름, 탭 번호 또는 None)
VIEWS = [("date", "날짜", None), ("cal", "달력", None), ("clock", "시계", None), ("brief", "브리핑", 0),
         ("imp", "중요", 1), ("unread", "안 읽음", 2), ("sched", "일정", 3), ("memo", "메모", 4)]
TAB_KEYS = [k for k, _, i in VIEWS if i is not None]
EDGE_CURSOR = {frozenset("L"): Qt.SizeHorCursor, frozenset("R"): Qt.SizeHorCursor,
               frozenset("T"): Qt.SizeVerCursor, frozenset("B"): Qt.SizeVerCursor,
               frozenset("LT"): Qt.SizeFDiagCursor, frozenset("RB"): Qt.SizeFDiagCursor,
               frozenset("RT"): Qt.SizeBDiagCursor, frozenset("LB"): Qt.SizeBDiagCursor}


def ui_pt(s):
    """탭·제목 글자 크기: 최소 크기일 때 설정값(기본 10pt), 창을 키우면 같이 커짐 (최대 1.8배). 절대 10pt 미만 없음"""
    base = max(10, s.get("ui_font", 10))
    if not s.get("ui_scale", True):
        return base
    n_min = s.get("_nmin") or 160
    return max(base, round(base * min(1.8, size_n(s) / n_min)))


def make_style(s):
    """글꼴·글자 크기는 스타일 시트로 지정 (setFont는 스타일 시트에 덮여서 적용이 안 됨)"""
    bg, tc, P = QColor(s["bg_color"]), s["text_color"], palette(s)
    up, cp, fam = ui_pt(s), s["font_size"], s["font_family"]
    a = max(1, round(s["bg_alpha"] * 2.55))  # 0%여도 1/255는 남겨서 클릭이 통과되지 않게
    d = dim(tc, 150)
    dc = f"rgba({d.red()},{d.green()},{d.blue()},150)"
    menu_bg, menu_fg, menu_sel = ("#ffffff", "#222222", "#e8eef7") if is_light(s) else ("#2a2d35", "#eeeeee", "#3d4250")
    return f"""
* {{ font-family: '{fam}'; }}
#panel {{ background: rgba({bg.red()},{bg.green()},{bg.blue()},{a}); border-radius: 12px; }}
QLabel {{ color: {tc}; font-size: {cp}pt; }}
#status {{ color: {dc}; font-size: {max(8, up - 1)}pt; }}
#date {{ font-size: {up + 3}pt; font-weight: bold; }}
QListWidget, QTextBrowser {{ background: transparent; border: none; color: {tc}; font-size: {cp}pt; }}
QTextEdit {{ background: rgba(128,128,128,25); border: 1px solid rgba(128,128,128,70); border-radius: 6px;
            color: {tc}; font-size: {cp}pt; padding: 4px; }}
QListWidget::item {{ padding: 6px 4px; border-bottom: 1px solid rgba(128,128,128,60); }}
QListWidget::item:selected {{ background: rgba(128,128,128,60); }}
QTabBar::tab {{ background: transparent; color: {dc}; padding: 4px 8px; font-size: {up}pt; }}
QTabBar::tab:selected {{ color: {tc}; border-bottom: 2px solid {P['accent']}; }}
QPushButton {{ background: transparent; color: {tc}; border: none; padding: 0 6px; font-size: {up}pt; }}
QPushButton:hover {{ background: rgba(128,128,128,50); border-radius: 4px; }}
QMenu {{ background: {menu_bg}; color: {menu_fg}; border: 1px solid #888; font-size: 10pt; padding: 4px 0; }}
QMenu::item {{ padding: 5px 34px 5px 14px; }}
QMenu::right-arrow {{ margin-right: 10px; }}
QMenu::indicator {{ width: 14px; margin-left: 4px; }}
QMenu::separator {{ height: 1px; background: rgba(128,128,128,90); margin: 4px 8px; }}
QMenu::item:selected {{ background: {menu_sel}; }}
QScrollBar:vertical {{ width: 6px; background: transparent; }}
QScrollBar::handle:vertical {{ background: rgba(128,128,128,120); border-radius: 3px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""


class Bridge(QObject):  # 작업 스레드 -> UI 스레드 신호
    progress = Signal(str)
    acct_ok = Signal(str)  # 계정 로그인 성공 (분석이 끝나기 전에 오류 표시를 바로 지우기 위해)
    done = Signal(dict)
    failed = Signal(str)


class Fetcher:
    def __init__(self, bridge):
        self.b, self.busy, self.dirty, self.pending = bridge, False, True, False
        self.accts, self.labels = {}, {}
        self.sm = Summarizer(None, data("cache_v2.json"))
        p = data("contacts.json")
        self.contacts = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def reload(self):
        """설정창에서 계정·엔진이 바뀌었을 때"""
        self.dirty = True
        self.start()

    def start(self):
        if self.busy:
            self.pending = True  # 지금 작업이 끝나면 한 번 더
            return
        self.busy = True
        threading.Thread(target=self._run, daemon=True).start()

    def _contacts(self, name, cl):
        """주고받은 사람(내가 보낸 메일의 받는 사람) 주소 목록, 6시간 캐시"""
        c = self.contacts.get(name)
        if c and time.time() - c["ts"] < CONTACTS_TTL:
            return set(c["addrs"])
        try:
            addrs = cl.contacts()
        except Exception:
            addrs = set(c["addrs"]) if c else set()
        self.contacts[name] = {"ts": time.time(), "addrs": sorted(addrs)}
        data("contacts.json").write_text(json.dumps(self.contacts, ensure_ascii=False), encoding="utf-8")
        return addrs

    def _run(self):
        try:
            mail_sources.PRIMARY_ONLY = CFG["mail"].get("primary_only", True)
            if self.dirty:
                self.accts = make_clients(CFG["accounts"])
                self.labels = {a["name"]: a.get("label", a["name"]) for a in CFG["accounts"]}
                self.sm.engine, self.sm.ctx = make_engine(CFG), CFG.get("user_context", "")
                self.dirty = False
            g = CFG["mail"]
            recs, today, errs = [], set(), []
            engine = self.sm.engine
            if engine is not None:  # 요약 엔진 점검 (Ollama가 꺼져 있으면 자동으로 켜 봄)
                self.b.progress.emit(f"요약 엔진({engine.name}) 확인 중…")
                if (msg := engine.ping()):
                    errs.append({"name": "__engine__", "label": "요약 엔진", "msg": msg,
                                 "pull": bool(getattr(engine, "missing_model", False))})
                    self.sm.engine = None  # 이번에는 요약 없이 메일만 표시 (메일마다 실패하지 않게)
            for name, cl in self.accts.items():
                label = self.labels[name]
                try:
                    self.b.progress.emit(f"{label} 확인 중…")
                    cl.open()
                    self.b.acct_ok.emit(name)
                    self.b.progress.emit(f"{label} 주고받은 사람 확인 중…")
                    people = self._contacts(name, cl)
                    unread = {f"{name}:{i}" for i in cl.unread(g["unread_days"], g["max_unread"])}
                    recent = {f"{name}:{i}" for i in cl.recent(g["brief_days"], g["max_brief"])}
                    ids = list(unread | recent)
                    for i, key in enumerate(ids, 1):
                        rec = self.sm.cached(key)
                        if rec is None:
                            self.b.progress.emit(f"{label} 분석 중 {i}/{len(ids)}")
                            mail = cl.get(key.split(":", 1)[1], g["max_body_chars"])
                            is_contact = parseaddr(mail["sender"])[1].lower() in people
                            rec = self.sm.analyze(dict(mail, id=key, account=label, contact=is_contact))
                        recs.append(dict(rec, unread=key in unread,
                                         contact=parseaddr(rec["sender"])[1].lower() in people))
                    today |= recent
                except Exception as e:  # 한 계정이 실패해도 나머지는 계속
                    errs.append({"name": name, "label": label, "msg": str(e)})
                finally:
                    cl.close()
            self.b.progress.emit("브리핑 작성 중…")
            cutoff = (time.time() - g["brief_days"] * 86400) * 1000  # IMAP은 날짜 단위 검색이라 시간으로 한 번 더 거름
            brief = self.sm.brief([r for r in recs if r["id"] in today and r["ts"] >= cutoff])
            self.sm.engine = engine
            self.sm.save()
            self.b.done.emit({"recs": recs, "brief": brief, "errs": errs, "n_accts": len(self.accts)})
        except Exception as e:
            self.b.failed.emit(str(e))
        finally:
            self.busy = False
            if self.pending:
                self.pending = False
                self.start()


class Widget(QWidget):
    def __init__(self):
        super().__init__()
        self.defaults = {k: v for k, v in CFG["ui"].items() if k not in ("w", "h")}
        self.s = dict(CFG["ui"])
        if SETTINGS.exists():
            self.s.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        self.known_urgent = self.last_data = self.dlg = self.sel_date = self._cursor = self._op = None
        self.recs_by_id, self._n, self.viewer = {}, 0, None
        p = data("marks.json")  # 내가 직접 '중요' 표시/해제한 메일 {id: True/False}
        self.marks = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        self.today = QDate.currentDate()
        self.store = ScheduleStore(data("schedule.json"))
        self.save_timer = QTimer(self, singleShot=True, interval=400)  # 이동·크기 변경이 끝나면 저장
        self.save_timer.timeout.connect(self._save)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowIcon(app_icon())
        self._apply_flags()

        self.panel = panel = QFrame(objectName="panel")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSizeConstraint(QLayout.SetNoConstraint)  # 창을 줄이면 달력·시계도 같이 줄어들도록
        root.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 8, 12, 8)

        # 상단 바: 상태(계정 오류는 클릭하면 로그인 창) / 새로고침 / 핀 / 숨기기
        self.head = QWidget()
        head = QHBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel("", objectName="status", textFormat=Qt.RichText)
        self.status.linkActivated.connect(self._on_link)
        head.addWidget(self.status, 1)
        self.btn_note = QPushButton("🗒")
        self.btn_note.setToolTip("새 스티커 메모")
        self.btn_ai = QPushButton("🤖")
        self.btn_ai.setToolTip("AI 패널 (Claude · ChatGPT · Gemini · 위젯 AI)")
        self.ai = None
        self.btn_unread = QPushButton("")  # 안 읽은 메일 수 (항상 표시)
        self.btn_unread.setToolTip("안 읽은 메일 보기")
        self.btn_unread.setVisible(False)
        self.btn_ref, btn_hide = QPushButton("⟳"), QPushButton("✕")
        self.btn_ref.setToolTip("새로고침")
        btn_hide.setToolTip("트레이로 숨기기")
        self.lock = LockButton()
        self.lock.setChecked(bool(self.s.get("pos_locked")))
        self.pin = PinButton()
        self.pin.setChecked(self.s["pinned"])
        self.btn_min = QPushButton("–")
        self.btn_min.setToolTip("최소화: 상단 바만 남기고 접기")
        for b in (self.btn_unread, self.btn_note, self.btn_ai, self.btn_ref, self.lock, self.pin, self.btn_min, btn_hide):
            head.addWidget(b)
        lay.addWidget(self.head)

        # 날짜 + 달력 | 시계(남은 공간 가운데). 각각 떼어서 따로 둘 수 있음
        self.date_lbl = QLabel(objectName="date")
        self.cal = MiniCalendar(self.s, self.store.days_in)
        self.clock = Clock(self.s)
        self.cal_box = QWidget()
        cb = QVBoxLayout(self.cal_box)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.addWidget(self.date_lbl)
        cb.addWidget(self.cal)
        self.clock_box = QWidget()
        kb = QHBoxLayout(self.clock_box)
        kb.setContentsMargins(0, 0, 0, 0)
        kb.addStretch(1)
        kb.addWidget(self.clock, 0, Qt.AlignVCenter)
        kb.addStretch(1)
        top = QHBoxLayout()
        self.cal_slot, self.clock_slot = QVBoxLayout(), QVBoxLayout()
        self.cal_slot.addWidget(self.cal_box)
        self.clock_slot.addWidget(self.clock_box)
        top.addLayout(self.cal_slot)
        top.addLayout(self.clock_slot, 1)
        lay.addLayout(top)

        # 탭: 브리핑 / 중요 / 안 읽음 / 일정  + 탭 줄 오른쪽 끝 👁
        self.btn_view = QPushButton("🐵")
        self.btn_view.setToolTip("클릭: 탭 숨기기 / 다시 보이기 (달력·시계는 그대로)\n특정 부분만 숨기려면 그 위에서 우클릭")
        self.tabs = Tabs(self.btn_view)
        self.brief = QTextBrowser(openLinks=False)
        self.brief.anchorClicked.connect(lambda url: self._on_link(url.toString()))
        self.lst_imp, self.lst_unread = QListWidget(), QListWidget()
        for lst in (self.lst_imp, self.lst_unread):
            lst.setWordWrap(True)
            lst.itemDoubleClicked.connect(self._view)
        self.unread_page = QWidget()
        uv = QVBoxLayout(self.unread_page)
        uv.setContentsMargins(0, 4, 0, 0)
        urow = QHBoxLayout()
        self.unread_title = QLabel("", textFormat=Qt.RichText)
        self.unread_title.linkActivated.connect(lambda u: self._on_link(u))
        self.btn_allread = QPushButton("✓ 모두 읽음")
        self.btn_allread.setToolTip("안 읽은 메일을 모두 읽음으로 표시 (메일함에도 반영)")
        urow.addWidget(self.unread_title, 1)
        urow.addWidget(self.btn_allread)
        uv.addLayout(urow)
        uv.addWidget(self.lst_unread)
        self.sched_page = QWidget()
        sv = QVBoxLayout(self.sched_page)
        sv.setContentsMargins(0, 4, 0, 0)
        srow = QHBoxLayout()
        self.sched_title = QLabel()
        self.btn_all, btn_add = QPushButton("전체 보기"), QPushButton("＋ 추가")
        srow.addWidget(self.sched_title, 1)
        srow.addWidget(self.btn_all)
        srow.addWidget(btn_add)
        self.lst_sched = QListWidget()
        self.lst_sched.setWordWrap(True)
        self.lst_sched.itemDoubleClicked.connect(lambda it: it.data(Qt.UserRole) and self._edit_event(it.data(Qt.UserRole)))
        sv.addLayout(srow)
        sv.addWidget(self.lst_sched)
        self.tabs.addTab(self.brief, "브리핑")
        self.tabs.addTab(self.lst_imp, "중요")
        self.tabs.addTab(self.unread_page, "안 읽음")
        self.tabs.addTab(self.sched_page, "일정")
        # 메모 탭: 스티커 메모 목록 + 바로 쓰기 (스티커와 내용이 같이 바뀜)
        self.memo_page = QWidget()
        mv = QVBoxLayout(self.memo_page)
        mv.setContentsMargins(0, 4, 0, 0)
        mrow = QHBoxLayout()
        self.memo_title = QLabel("메모")
        b_mnew, b_mout = QPushButton("＋ 새 메모"), QPushButton("🗒 스티커로 꺼내기")
        mrow.addWidget(self.memo_title, 1)
        mrow.addWidget(b_mout)
        mrow.addWidget(b_mnew)
        self.lst_memo = QListWidget()
        self.lst_memo.setMaximumHeight(170)
        self.memo_edit = QTextEdit(placeholderText="위 목록에서 메모를 고르거나 ＋ 새 메모를 누르세요")
        self.memo_edit.setEnabled(False)
        mv.addLayout(mrow)
        mv.addWidget(self.lst_memo)
        mv.addWidget(self.memo_edit, 1)
        self.tabs.addTab(self.memo_page, "메모")
        self.memo_id = None
        b_mnew.clicked.connect(lambda *_: self._memo_new())
        b_mout.clicked.connect(lambda *_: self.memo_id and self.notes.focus(self.memo_id))
        self.lst_memo.currentItemChanged.connect(lambda cur, _: self._memo_select(cur))
        self.lst_memo.itemDoubleClicked.connect(lambda it: self.notes.focus(it.data(Qt.UserRole)))
        self.memo_edit.textChanged.connect(self._memo_typed)
        for w in (self.lst_imp, self.lst_unread, self.lst_sched, self.lst_memo, self.brief, self.tabs):  # 부분별 우클릭 메뉴
            w.setContextMenuPolicy(Qt.CustomContextMenu)
            w.customContextMenuRequested.connect(lambda pos, w=w: self._menu(pos, w))
        self.tabs_slot = QVBoxLayout()
        self.tabs_slot.addWidget(self.tabs)
        lay.addLayout(self.tabs_slot, 1)
        lay.addStretch(0)  # 탭을 숨기면 위쪽으로 모이게
        self.sections = {"cal": ("달력", self.cal_box, self.cal_slot), "clock": ("시계", self.clock_box, self.clock_slot),
                         "mail": ("메일", self.tabs, self.tabs_slot)}
        self.detached = {}
        self.grip = QSizeGrip(self)  # 줄을 차지하지 않게 오른쪽 아래 구석에 겹쳐 둠 (resizeEvent에서 위치)
        self.btn_peek = QPushButton("🙈", self)  # 탭을 모두 숨겼을 때만 구석에 보이는 '탭 다시 보이기' 버튼
        self.btn_peek.setToolTip("탭 다시 보이기")
        self.btn_peek.setFixedSize(26, 22)
        self.btn_peek.setVisible(False)
        self.btn_peek.clicked.connect(lambda *_: self._toggle_tabs())

        self.bridge = Bridge()
        self.bridge.progress.connect(lambda t: self.status.setText(escape(t)))
        self.bridge.done.connect(self._render)
        self.bridge.acct_ok.connect(self._clear_err)
        self.bridge.failed.connect(lambda e: self.status.setText(escape(f"오류: {e[:60]}")))
        self.fetcher = Fetcher(self.bridge)

        self._apply_ui()
        self._restore()
        self.notes = NoteManager(data("notes.json"), self.s["font_family"], on_change=self._memo_refresh)
        for k, g in list(self.s.get("detached", {}).items()):  # 떼어 두었던 영역 복원
            self._detach(k, g)
        self._sched_changed()
        for c in self.findChildren(QWidget):  # 테두리 위에서 커서 모양을 바꾸려면 필요
            c.setMouseTracking(True)
        self.setMouseTracking(True)

        self.btn_view.clicked.connect(lambda *_: self._toggle_tabs())
        self.btn_min.clicked.connect(lambda *_: self._toggle_min())
        self.btn_ai.clicked.connect(lambda *_: self._toggle_ai())
        self.btn_unread.clicked.connect(lambda *_: (self._set_show("unread", True), self.tabs.setCurrentWidget(self.unread_page)))
        self.btn_allread.clicked.connect(lambda *_: self._mark_all_read())
        self.lock.toggled.connect(lambda on: on != bool(self.s.get("pos_locked")) and self._set("pos_locked", on))
        self.btn_ref.clicked.connect(lambda *_: self.fetcher.start())
        btn_hide.clicked.connect(lambda *_: self.hide())
        self.btn_all.clicked.connect(lambda *_: self._day_clicked(None, clear_cal=True))
        btn_add.clicked.connect(lambda *_: self._add_event())
        self.pin.toggled.connect(self._toggle_pin)
        self.clock.toggled.connect(lambda *_: self._changed("clock_mode"))
        self.cal.dayClicked.connect(self._day_clicked)
        self.cal.dayDoubleClicked.connect(lambda d: self._add_event({"date": d.toString("yyyy-MM-dd")}))

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.fetcher.start())
        self.timer.start(int(CFG["refresh_minutes"] * 60_000))
        self.tick = QTimer(self)  # 1초마다 시계, 30초마다 일정 알림, 자정에 날짜 갱신
        self.tick.timeout.connect(self._tick)
        self.tick.start(1000)
        self._tray()
        self.btn_note.clicked.connect(lambda *_: self._memo_new())
        self._memo_refresh()
        QTimer.singleShot(300, self.notes.open_all)
        QTimer.singleShot(500, lambda: self.fetcher.start())
        self.upd = None  # 받아 둔 업데이트 ("ready"/"installer", info)
        self.upd_timer = QTimer(self)  # 6시간마다 업데이트 확인
        self.upd_timer.timeout.connect(lambda: self._check_update())
        self.upd_timer.start(6 * 3600_000)
        QTimer.singleShot(20_000, lambda: self._check_update())
        QTimer.singleShot(60_000, updater.mark_ok)  # 1분 정상 실행 -> 새 버전 확정
        if not CFG["accounts"]:  # 처음 설치: 계정 추가 화면 열기
            QTimer.singleShot(900, lambda: self.open_settings(1))
        if CFG["engine"] == "none" and not self.s.get("ai_setup_shown"):  # 처음 설치: AI 연결 도우미
            QTimer.singleShot(1500, self.ai_setup)

    # ---------- 설정 반영 ----------
    def _apply_ui(self):
        s = self.s
        self._restyle(force=True)
        self._set_date()
        self.pin.color = QColor(s["text_color"])
        self.pin.update()
        self.clock.apply()
        self.cal.apply()
        self.grip.setVisible(not s.get("pos_locked", False))
        self.lock.blockSignals(True)
        self.lock.setChecked(bool(s.get("pos_locked")))
        self.lock.blockSignals(False)
        self.lock.color = QColor(s["text_color"])
        self._autoscale(force=True)
        show = self._show()
        self.date_lbl.setVisible(show["date"])
        self.cal.setVisible(show["cal"])
        self.clock.setVisible(show["clock"])
        for key, _, idx in VIEWS:
            if idx is not None:
                self.tabs.setTabVisible(idx, show[key])
        self.tabs.refresh()
        for k, p in getattr(self, "detached", {}).items():
            self._detached_changed(k, p)
        self.btn_view.setText("🐵" if self.tabs.any_visible() else "🙈")
        # 최소화(접기): 위젯 안에 있는 달력·시계·탭을 숨기고 상단 바만 (떼어낸 창은 그대로)
        mini = bool(self.s.get("mini"))
        here = [self.sections[k][1] for k in self.sections if k not in self.detached]
        tabs_here = self.tabs in here
        if mini:
            for w in here + [self.grip]:
                w.setVisible(False)
        else:
            for w in (self.cal_box, self.clock_box):
                if w in here:
                    w.setVisible(True)
            # 탭을 모두 숨기면 탭 줄도 통째로 숨김 (빈 줄이 공간을 차지하지 않게)
            if tabs_here:
                self.tabs.setVisible(self.tabs.any_visible())
            self.grip.setVisible(not self.s.get("pos_locked", False))
        self.btn_peek.setVisible(tabs_here and not mini and not self.tabs.any_visible())
        self._place_corner()
        self.btn_min.setText("□" if mini else "–")
        QTimer.singleShot(0, self._apply_min)  # 글자 크기가 반영된 뒤 최소 크기 계산
        self.btn_min.setToolTip("펼치기: 원래 크기로" if mini else "최소화: 상단 바만 남기고 접기")
        if self.last_data:
            self._render(self.last_data, notify=False)
        self._render_sched()
        if self.isVisible():
            QTimer.singleShot(0, self._fit_height)

    def _changed(self, key):
        """설정창/시계/핀/우클릭 메뉴에서 값이 바뀌었을 때"""
        if key in ("pinned", "all") and self.pin.isChecked() != self.s["pinned"]:
            self.pin.setChecked(self.s["pinned"])  # -> _toggle_pin
        self._apply_ui()
        self._save()
        if self.dlg and key != "all":
            self.dlg.sync()

    def _autoscale(self, force=False):
        """창 크기에 맞춰 달력·시계 기준 크기(_n) 계산"""
        s = self.s
        if not hasattr(self, "tabs"):
            return
        if not s.get("auto_scale", True):
            if force:
                self.clock.apply()
                self.cal.apply()
            return
        g = self._geom_parts()
        if not g["cal"] and not g["clock"]:
            return self._restyle()
        n_min = self._n_min()
        date_w = self.date_lbl.sizeHint().width() if g["date"] else 0
        date_h = self.date_lbl.sizeHint().height() + 6 if g["date"] else 0
        W = self.width() - g["side"]
        # 가로: 왼쪽(날짜·달력 폭) + 오른쪽(시계 = 왼쪽 높이 = date_h + 8/7·n)
        ck = 8 / 7 if g["clock"] else 0
        dh = date_h if g["clock"] else 0
        n_w = (W - dh) / (1.3 + ck) if g["cal"] else 9999
        if not g["cal"] or 1.3 * n_w < date_w:  # 날짜 글자가 달력보다 넓으면 그 폭을 먼저 확보
            n_w = (W - date_w - dh) / ck if ck else 9999
        # 세로: 날짜 + 달력(8/7·n) 이 위쪽 공간 안에 (탭이 있으면 위쪽은 절반까지)
        top = self.height() - g["fixed"]
        if g["tabs"]:
            top *= 0.5
        n_h = (top - date_h) * 7 / 8
        n = int(max(n_min, min(440, n_w, n_h)))
        if force or abs(n - (s.get("_n") or 0)) >= 2:
            s["_n"] = n
            self.cal.apply()
        self._fit_clock(n, date_h)
        self._restyle()

    def _date_font(self, pt):
        f = QFont(self.s["font_family"], pt)
        f.setBold(True)
        return QFontMetrics(f)

    def _n_min(self):
        """가장 작은 달력 크기(n): ① 달력 숫자가 10pt 이상 ② 달력 폭 ≥ 가장 긴 날짜 글자 폭 (날짜 글자 13pt)"""
        px10 = 10 * self.logicalDpiY() / 72                      # 10pt를 픽셀로
        by_font = px10 * 7 / 0.6                                 # 달력 숫자 크기 = 칸 높이(n/7) × 0.6
        fm = self._date_font(max(10, self.s.get("ui_font", 10)) + 3)
        date_w = max(fm.horizontalAdvance(self.date_lbl.text()), fm.horizontalAdvance("2026년 12월 30일 수요일")) + 12
        n_min = int(max(by_font, date_w / 1.3)) + 1
        self.s["_nmin"] = n_min
        return n_min

    def _fit_clock(self, n, date_h):
        """시계 크기 = 왼쪽(날짜+달력) 높이. 아날로그는 그 지름, 디지털은 같은 가로 폭"""
        if "clock" in self.detached:
            return
        block = date_h + n * 8 / 7
        nc = int(block if self.s["clock_mode"] == "analog" else block / 1.5)
        if self.clock.n_override != nc:
            self.clock.n_override = nc
            self.clock.apply()

    def _geom_parts(self):
        """지금 위젯 안에 보이는 부분과 고정 여백"""
        show, det = self._show(), getattr(self, "detached", {})
        mini = bool(self.s.get("mini"))
        return {"cal": show["cal"] and "cal" not in det and not mini,
                "clock": show["clock"] and "clock" not in det and not mini,
                "date": show["date"] and "cal" not in det and not mini,
                "tabs": self._tabs_here() and not mini,
                "side": 24 + 30,                                         # 좌우 여백 + 달력·시계 사이
                "fixed": self.head.sizeHint().height() + 8 + 8 + 12}     # 상단 바 + 위아래 여백 + 줄 간격

    def _min_size(self):
        """최소 창 크기 = 글자 10pt·날짜 13pt·달력 숫자 10pt가 유지되고, 달력이 날짜 폭보다 좁아지지 않고,
        시계가 왼쪽 높이에 맞춰진 상태가 다 들어가는 크기 (시계 모양과 상관없이 같음)"""
        g = self._geom_parts()
        head_w = self.head.minimumSizeHint().width() + 24
        if self.s.get("mini"):
            return head_w, self.head.sizeHint().height() + 16
        n = self._n_min()
        fm = self._date_font(max(10, self.s.get("ui_font", 10)) + 3)
        date_w = max(fm.horizontalAdvance(self.date_lbl.text()), fm.horizontalAdvance("2026년 12월 30일 수요일")) + 12
        date_h = fm.height() + 10 if g["date"] else 0
        block = date_h + n * 8 / 7
        left_w = max(1.3 * n if g["cal"] else 0, date_w if g["date"] else 0)
        clock_w = block if g["clock"] else 0
        w = max(head_w, g["side"] + left_w + clock_w)
        top = block if (g["cal"] or g["clock"]) else date_h
        h = g["fixed"] + top
        if g["tabs"]:  # 위쪽이 절반 이하가 되도록 + 탭 줄과 내용 몇 줄
            h = max(g["fixed"] + 2 * top, h + self.tabs.bar.sizeHint().height() + 110)
        return int(w + 4), int(h + 4)

    def _apply_min(self):
        mw, mh = self._min_size()
        self.setMinimumSize(mw, mh)
        if self.isVisible() and (self.width() < mw or self.height() < mh):
            self.resize(max(self.width(), mw), max(self.height(), mh))

    def _tabs_here(self):
        return self.tabs.any_visible() and "mail" not in getattr(self, "detached", {})

    def _restyle(self, force=False):
        """탭·제목 글자 크기가 바뀌었을 때만 스타일 다시 적용 (위젯 + 떼어낸 창)"""
        key = (ui_pt(self.s), self.s["font_size"], self.s["font_family"], self.s["text_color"], self.s["bg_color"],
               self.s["bg_alpha"])
        if not force and key == getattr(self, "_style_key", None):
            return
        self._style_key = key
        css = make_style(self.s)
        self.setStyleSheet(css)
        for p in getattr(self, "detached", {}).values():
            p.setStyleSheet(css)

    # ---------- 영역 분리 (달력·시계·메일을 따로 떼어 두기) ----------
    def _detach(self, key, geom=None):
        if key in self.detached:
            return
        title, w, slot = self.sections[key]
        slot.removeWidget(w)
        p = Detached(title, lambda k=key: self._attach(k), lambda pnl, k=key: self._detached_changed(k, pnl),
                     lambda child, k=key: self._menu(None, self._detached_src(k, child)))
        p.set_flags(self.s["pinned"])
        p.setStyleSheet(make_style(self.s))
        p.body.addWidget(w)
        w.show()
        if geom is None:
            g, a = self.frameGeometry(), self._screen_area()
            size = {"cal": (300, 320), "clock": (260, 280), "mail": (420, 560)}[key]
            x = g.left() - size[0] - 10 if g.left() - size[0] - 10 > a.left() else g.right() + 10
            geom = [x, g.top() + 40 * len(self.detached), *size]
        self.detached[key] = p
        p.setGeometry(*geom)
        p.show()
        self.s.setdefault("detached", {})[key] = list(geom)
        self._apply_ui()
        self._save()

    def _attach(self, key):
        p = self.detached.pop(key, None)
        if p is None:
            return
        title, w, slot = self.sections[key]
        p.body.removeWidget(w)
        slot.addWidget(w)
        w.show()
        if key == "cal":
            self.cal.n_override = None
        if key == "clock":
            self.clock.n_override = None
        p.close()
        p.deleteLater()
        self.s.get("detached", {}).pop(key, None)
        self._apply_ui()
        self._save()

    def _detached_src(self, key, child):
        return {"cal": self.cal, "clock": self.clock}.get(key) or self.tabs

    def _detached_changed(self, key, p):
        """떼어낸 창 크기에 맞춰 달력·시계 크기 조절 + 위치 저장"""
        w, h = p.width() - 24, p.height() - 50
        if key == "clock":
            n = min(w, h) if self.s["clock_mode"] == "analog" else min(w / 1.5, h / 0.55)
            self.clock.n_override = int(max(60, n))
            self.clock.apply()
        elif key == "cal":
            self.cal.n_override = int(max(60, min(w / 1.3, (h - 30) / (8 / 7))))
            self.cal.apply()
        g = p.geometry()
        self.s.setdefault("detached", {})[key] = [g.x(), g.y(), g.width(), g.height()]
        self.save_timer.start()

    def _set(self, key, value):
        self.s[key] = value
        self._changed(key)

    def _set_theme(self, key):
        self.s.update(THEMES[key])
        self._changed("theme")

    def _cfg_changed(self):
        """설정창에서 계정·엔진이 바뀌었을 때: 저장 후 다시 불러오기"""
        save_config(CFG)
        self.timer.setInterval(int(CFG["refresh_minutes"] * 60_000))
        self.fetcher.reload()

    def open_settings(self, tab=0):
        if self.dlg is None:
            self.dlg = SettingsDialog(self.s, self.defaults, self._changed, CFG, self._cfg_changed)
        self.dlg.sync()
        self.dlg.tabs.setCurrentIndex(tab)
        self.dlg.show()
        self.dlg.raise_()
        self.dlg.activateWindow()

    def _set_date(self):
        d = QDate.currentDate()
        self.date_lbl.setText(f"{d.year()}년 {d.month()}월 {d.day()}일 {WEEK[d.dayOfWeek() - 1]}요일")

    def _tick(self):
        self.clock.update()
        self._n += 1
        if QDate.currentDate() != self.today:
            self.today = QDate.currentDate()
            self._set_date()
            self._sched_changed()
        if self._n % 30 == 0:
            for e in self.store.due(datetime.now()):
                self._notify("📅 일정 알림", f"{e['date']} {e['time'] or '종일'}\n{e['title']}")

    # ---------- 보기 (숨기기) ----------
    def _show(self):
        return {k: self.s.get("show", {}).get(k, True) for k, _, _ in VIEWS}

    def _set_show(self, key, on):
        self.s["show"] = dict(self._show(), **{key: on})  # 새 dict로 교체 (기본값 dict를 건드리지 않게)
        self._changed("show")

    def _toggle_tabs(self):
        """👁 버튼: 탭(브리핑·중요·안 읽음·일정)만 숨기기/복원. 날짜·달력·시계는 그대로"""
        show = self._show()
        if any(show[k] for k in TAB_KEYS):
            self.s["tabs_saved"] = {k: show[k] for k in TAB_KEYS}
            self.s["show"] = dict(show, **{k: False for k in TAB_KEYS})
        else:
            saved = self.s.get("tabs_saved") or {}
            if not any(saved.values()):
                saved = {k: True for k in TAB_KEYS}
            self.s["show"] = dict(show, **saved)
        self._changed("show")

    def _toggle_min(self):
        """– : 상단 바만 남기고 접기 / □ : 원래 크기로 펼치기"""
        if not self.s.get("mini"):
            self.s["h_before_mini"] = self.height()
        self.s["mini"] = not self.s.get("mini")
        self._apply_ui()
        h = self.head.sizeHint().height() + 16 if self.s["mini"] else self.s.get("h_before_mini", 780)
        QTimer.singleShot(0, lambda: (self._apply_min(), self.resize(self.width(), max(h, self.minimumHeight())),
                                      self._save()))

    def _fit_height(self):
        """탭이 모두 숨겨지면 창 높이를 내용만큼 줄이고, 다시 보이면 원래 높이로"""
        if self.s.get("mini"):
            return
        tabs_on = self._tabs_here()
        if not tabs_on and not self.s.get("compact"):
            self.s.update(compact=True, h_full=self.height())
            self.resize(self.width(), self.minimumSizeHint().height())
        elif tabs_on and self.s.get("compact"):
            self.s["compact"] = False
            self.resize(self.width(), max(self.s.get("h_full", 780), self.minimumSizeHint().height()))

    def _fill_view_menu(self, menu):
        show = self._show()
        for key, name, _ in VIEWS:
            act = QAction(("🐵 " if show[key] else "🙈 ") + name, menu, checkable=True, checked=show[key])
            act.toggled.connect(lambda on, k=key: self._set_show(k, on))
            menu.addAction(act)
        menu.addSeparator()
        for text, val in (("🐵 모두 보이기", True), ("🙈 모두 숨기기", False)):
            act = QAction(text, menu)
            act.triggered.connect(lambda *_, v=val: (self.s.update(show={k: v for k, _, _ in VIEWS}),
                                                     self._changed("show")))
            menu.addAction(act)

    # ---------- 창 배치 (Windows 창 분할처럼) ----------
    def _screen_area(self, gp=None):
        scr = QApplication.screenAt(gp) if gp is not None else None
        return (scr or self.screen() or QApplication.primaryScreen()).availableGeometry()

    def _place(self, kind, gp=None):
        """kind: left/right/tl/tr/bl/br/right3/restore — 화면 절반·1/4·1/3에 붙이기"""
        if kind == "restore":
            pre = self.s.get("pre_snap")
            if pre:
                self.setGeometry(QRect(*pre))
            self.s["snapped"] = False
            return self._save()
        a = self._screen_area(gp)
        if not self.s.get("snapped"):
            g = self.geometry()
            self.s["pre_snap"] = [g.x(), g.y(), g.width(), g.height()]
        hw, hh = a.width() // 2, a.height() // 2
        r = {"left": QRect(a.left(), a.top(), hw, a.height()),
             "right": QRect(a.left() + hw, a.top(), a.width() - hw, a.height()),
             "tl": QRect(a.left(), a.top(), hw, hh), "tr": QRect(a.left() + hw, a.top(), a.width() - hw, hh),
             "bl": QRect(a.left(), a.top() + hh, hw, a.height() - hh),
             "br": QRect(a.left() + hw, a.top() + hh, a.width() - hw, a.height() - hh),
             "right3": QRect(a.right() - a.width() // 3 + 1, a.top(), a.width() // 3, a.height())}[kind]
        self.s["compact"] = False
        self.setGeometry(r)
        self.s["snapped"] = True
        self._save()

    def _snap_on_release(self, gp):
        """끌어서 놓을 때 마우스가 화면 가장자리에 닿아 있으면 창 분할"""
        a = self._screen_area(gp)
        L, R = gp.x() <= a.left() + 2, gp.x() >= a.right() - 2
        T, B = gp.y() <= a.top() + 2, gp.y() >= a.bottom() - 2
        kind = ("tl" if T else "bl" if B else "left") if L else ("tr" if T else "br" if B else "right") if R else None
        if kind:
            self._place(kind, gp)

    def _fill_place_menu(self, menu):
        for text, kind in (("◧ 왼쪽 절반", "left"), ("◨ 오른쪽 절반", "right"), ("▕ 오른쪽 1/3", "right3"),
                           ("◰ 왼쪽 위 1/4", "tl"), ("◳ 오른쪽 위 1/4", "tr"), ("◱ 왼쪽 아래 1/4", "bl"),
                           ("◲ 오른쪽 아래 1/4", "br"), ("↺ 원래 크기로", "restore")):
            act = QAction(text, menu)
            act.triggered.connect(lambda *_, k=kind: self._place(k))
            menu.addAction(act)

    def _section_at(self, pos, src):
        """우클릭한 곳이 어느 부분인지 -> (키, 이름)"""
        named = {self.cal: ("cal", "달력"), self.clock: ("clock", "시계"), self.date_lbl: ("date", "날짜")}
        if src in named:
            return named[src]
        idx = {self.brief: 0, self.lst_imp: 1, self.lst_unread: 2, self.lst_sched: 3, self.lst_memo: 4}.get(src)
        if src is self.tabs:
            bar = self.tabs.bar
            idx = bar.tabAt(bar.mapFrom(self.tabs, pos)) if pos is not None else -1
            if idx < 0:
                idx = self.tabs.currentIndex()
        return next(((k, n) for k, n, i in VIEWS if i is not None and i == idx), None)

    # ---------- 창 설정 ----------
    def _apply_flags(self):
        hint = Qt.WindowStaysOnTopHint if self.s["pinned"] else Qt.WindowStaysOnBottomHint
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | hint)

    def _toggle_pin(self, on):
        self.s["pinned"] = on
        self._apply_flags()
        self.show()
        for p in self.detached.values():
            p.set_flags(on)
            p.show()
        self._save()
        if self.dlg:
            self.dlg.sync()

    def _restore(self):
        self.resize(self.s["w"], self.s["h"])
        if "x" in self.s:
            self.move(self.s["x"], self.s["y"])
        else:
            g = QApplication.primaryScreen().availableGeometry()
            self.move(g.right() - self.width() - 20, g.top() + 40)

    def _save(self):
        g = self.geometry()
        self.s.update(x=g.x(), y=g.y(), w=g.width(), h=g.height())
        SETTINGS.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8")

    def _tray(self):
        self.tray = QSystemTrayIcon(app_icon(), self)
        menu = QMenu()
        for text, fn in (("보이기/숨기기", self._toggle_visible), ("새 메모", lambda: self.notes.new()),
                         ("메모 모두 보이기", lambda: self.notes.open_all(False)),
                         ("설정…", self.open_settings), ("새로고침", self.fetcher.start), ("종료", self._quit)):
            act = QAction(text, menu)
            act.triggered.connect(lambda *_, f=fn: f())
            menu.addAction(act)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: r == QSystemTrayIcon.Trigger and self._toggle_visible())
        self.tray.messageClicked.connect(self._tray_clicked)
        self._tray_msg = None
        self.tray.setToolTip("메일 위젯")
        self.tray.show()

    def _notify(self, title, text, kind=None):
        self._tray_msg = kind
        self.tray.showMessage(title, text)

    def _tray_clicked(self):
        if self._tray_msg == "update":
            self._apply_update()
        elif self._tray_msg == "installer":
            webbrowser.open(updater.PAGE)

    # ---------- 자동 업데이트 ----------
    def _check_update(self, manual=False):
        def done(r):
            self.upd = r or self.upd
            if r and r[0] == "ready":
                self._notify("🔄 업데이트 준비됨", f"v{r[1]['version']} — 이 알림을 누르거나 다음 실행 때 적용됩니다", "update")
                if manual and confirm("업데이트", f"v{r[1]['version']} 업데이트를 지금 적용할까요? (위젯이 다시 켜집니다)"):
                    self._apply_update()
            elif r:
                self._notify("🔄 새 설치 파일 필요", f"v{r[1]['version']} — 이 알림을 누르면 다운로드 페이지가 열립니다", "installer")
            elif manual:
                self._notify("🔄 업데이트", f"최신 버전입니다 (v{VERSION})" if updater.FROZEN else "개발 실행(python)에서는 자동 업데이트를 하지 않습니다")

        def fail(e):
            if manual:
                self._notify("🔄 업데이트 확인 실패", e)

        Job(updater.check, done, fail)

    def _apply_update(self):
        if self.upd and self.upd[0] == "installer":
            webbrowser.open(updater.PAGE)
            return
        self.notes.save()
        self._save()
        QProcess.startDetached(sys.executable, ["--restart"])
        QApplication.quit()

    def _toggle_visible(self):
        on = not self.isVisible()
        self.setVisible(on)
        for p in self.detached.values():
            p.setVisible(on)

    def _quit(self):
        self.notes.save()
        self._save()
        QApplication.quit()

    # ---------- 우클릭 메뉴 ----------
    def _menu(self, pos=None, src=None):
        """우클릭 메뉴: (그 자리 항목) → 🧰 기능 / 📌 고정 / 🐵 보기·숨기기 → 설정 / 트레이로 숨기기 / 종료"""
        m = QMenu(self)

        def add(menu, text, fn):
            act = QAction(text, menu)
            act.triggered.connect(lambda *_: fn())
            menu.addAction(act)

        def add_check(menu, text, key):
            act = QAction(text, menu, checkable=True, checked=bool(self.s.get(key)))
            act.toggled.connect(lambda on: self._set(key, on))
            menu.addAction(act)

        # ----- 우클릭한 항목에 대한 메뉴 -----
        lists = (self.lst_imp, self.lst_unread, self.lst_sched, self.lst_memo)
        it = src.itemAt(pos) if src in lists and pos is not None else None
        if src in (self.lst_imp, self.lst_unread) and it:
            rec = self.recs_by_id.get(it.data(Qt.UserRole + 1))
            if rec:
                add(m, "📖 메일 열기", lambda: self._view(it))
                add(m, "↩ 답장", lambda: self._view(it, reply=True))
                add(m, "🌐 브라우저에서 열기", lambda: self._open(it))
                if self._is_marked(rec):
                    add(m, "★ 중요에서 빼기", lambda: self._mark(rec, False))
                else:
                    add(m, "☆ 중요로 옮기기", lambda: self._mark(rec, True))
                if rec["unread"]:
                    add(m, "✓ 읽음으로 표시", lambda: self._set_read(rec))
                add(m, "📅 일정에 추가", lambda: self._add_event(self._mail_to_event(rec)))
                ai = m.addMenu("🤖 AI")
                add(ai, "답장 초안 쓰기", lambda: self._ai_draft(rec))
                add(ai, "이 메일 물어보기", lambda: self._ai_ask(rec))
        if src is self.lst_unread:
            add(m, "✓✓ 모두 읽음으로 표시", self._mark_all_read)
        if src is self.lst_sched:
            add(m, "＋ 일정 추가", self._add_event)
            eid = it.data(Qt.UserRole) if it else None
            if eid:
                add(m, "✏ 일정 수정", lambda: self._edit_event(eid))
                add(m, "🗑 일정 삭제", lambda: self._delete_event(eid))
        if src is self.lst_memo:
            add(m, "＋ 새 메모", self._memo_new)
            nid = it.data(Qt.UserRole) if it else None
            if nid:
                add(m, "🗒 스티커로 꺼내기", lambda: self.notes.focus(nid))
                add(m, "🗑 메모 삭제", lambda: self.notes.delete_id(nid))
        errs = (self.last_data or {}).get("errs") or []
        for e in errs:
            if e["name"] == "__engine__":
                add(m, "🧠 AI 연결하기", lambda p=bool(e.get("pull")): self.ai_setup(p))
            else:
                add(m, f"🔑 {e['label']} 로그인", lambda n=e["name"]: self._login(n))
        if m.actions():
            m.addSeparator()

        # ----- 🧰 기능 -----
        f = m.addMenu("🧰 기능")
        add(f, "🗒 새 메모", self._memo_new)
        add(f, "🗒 숨긴 메모 모두 꺼내기", lambda: self.notes.open_all(False))
        add(f, "🤖 AI 패널 열기/닫기", self._toggle_ai)
        add(f, "🧠 AI 연결 (요약·번역)", self.ai_setup)
        add(f, "🌓 다크/화이트 전환", lambda: self._set_theme("dark" if is_light(self.s) else "light"))
        sep = f.addMenu("↗ 분리")
        for key, (name, _, _) in self.sections.items():
            if key in self.detached:
                add(sep, f"⤓ {name} 합치기", lambda k=key: self._attach(k))
            else:
                add(sep, f"↗ {name} 분리", lambda k=key: self._detach(k))
        self._fill_place_menu(f.addMenu("🪟 창 배치 (화면 분할)"))
        if self.upd:
            v = self.upd[1]["version"]
            add(f, f"🔄 v{v} 적용 (재시작)" if self.upd[0] == "ready" else f"🔄 v{v} 설치 파일 받기", self._apply_update)
        else:
            add(f, f"🔄 업데이트 확인 (현재 v{VERSION})", lambda: self._check_update(True))

        # ----- 📌 고정 -----
        g = m.addMenu("📌 고정")
        add_check(g, "📌 항상 위에 표시", "pinned")
        add_check(g, "🔒 위치·크기 고정", "pos_locked")
        add_check(g, "🕒 시계 형식 고정", "clock_locked")

        # ----- 🐵 보기 / 숨기기 -----
        self._fill_view_menu(m.addMenu("🐵 보기 / 숨기기"))
        m.addSeparator()
        add(m, "⚙ 설정", self.open_settings)
        add(m, "트레이로 숨기기", self._toggle_visible)
        add(m, "종료", self._quit)
        m.exec(QCursor.pos())

    def contextMenuEvent(self, e):
        w = self.childAt(e.pos())
        self._menu(None, w if w in (self.cal, self.clock, self.date_lbl) else None)

    # ---------- 창 이동·크기 조절 (앱 전체 마우스 이벤트에서 직접 처리) ----------
    def _edges(self, gpos):
        """마우스가 창 테두리(EDGE px) 위면 {'L','R','T','B'} 중 해당 집합"""
        if self.s.get("pos_locked"):
            return None
        p, w, h = self.mapFromGlobal(gpos), self.width(), self.height()
        if not (0 <= p.x() < w and 0 <= p.y() < h):
            return None
        es = set()
        if p.x() < EDGE:
            es.add("L")
        elif p.x() >= w - EDGE:
            es.add("R")
        if p.y() < EDGE:
            es.add("T")
        elif p.y() >= h - EDGE:
            es.add("B")
        return frozenset(es) or None

    def _is_drag_area(self, p):
        """버튼·목록·달력 날짜·탭이 아닌 곳이면 True (그곳을 끌면 창 이동)"""
        w = self.childAt(p)
        if isinstance(w, QLabel) and "<a " in w.text():
            return False  # 링크가 있는 글자는 클릭되게
        if w is None or w in (self, self.panel, self.head, self.tabs, self.sched_page, self.unread_page, self.memo_page) \
                or isinstance(w, QLabel):
            return True
        if w is self.clock:
            return bool(self.s.get("clock_locked"))
        if w is self.cal:
            return self.cal._hit(self.cal.mapFrom(self, p))[0] is None
        return False

    def _edge_cursor(self, edges):
        shape = EDGE_CURSOR.get(edges) if edges else None
        if shape == self._cursor:
            return
        if self._cursor is not None:
            QApplication.restoreOverrideCursor()
        if shape is not None:
            QApplication.setOverrideCursor(shape)
        self._cursor = shape

    def eventFilter(self, obj, e):
        t = e.type()
        if t not in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        if not isinstance(obj, QWidget) or obj.window() is not self:
            return False
        gp = e.globalPosition().toPoint()
        if t == QEvent.MouseButtonPress:
            if e.button() != Qt.LeftButton or self.s.get("pos_locked"):
                return False
            edges = self._edges(gp)
            if edges:
                self._op = ("resize", edges, gp, QRect(self.geometry()))
                return True
            if self._is_drag_area(self.mapFromGlobal(gp)):
                ref = gp - self.frameGeometry().topLeft()
                if self.s.get("snapped") and self.s.get("pre_snap"):  # 붙어 있던 창을 끌면 원래 크기로
                    w0, h0 = self.s["pre_snap"][2:]
                    ratio = ref.x() / max(1, self.width())
                    self.resize(w0, h0)
                    ref = QPoint(int(w0 * ratio), min(ref.y(), h0 - 10))
                    self.s["snapped"] = False
                self._op = ("move", None, ref, None)
                return True
            return False
        if t == QEvent.MouseMove:
            if self._op and e.buttons() & Qt.LeftButton:
                kind, edges, ref, g0 = self._op
                if kind == "move":
                    self.move(self._magnet(gp - ref, gp))
                else:
                    self._resize_by(edges, gp - ref, g0)
                return True
            if not e.buttons():
                self._edge_cursor(self._edges(gp))
            return False
        if self._op:  # MouseButtonRelease
            kind = self._op[0]
            self._op = None
            if kind == "move":
                self._snap_on_release(gp)
            self._save()
            return True
        return False

    def _magnet(self, pt, gp):
        """화면 가장자리 근처면 딱 붙게"""
        a, x, y = self._screen_area(gp), pt.x(), pt.y()
        if abs(x - a.left()) < SNAP:
            x = a.left()
        elif abs(x + self.width() - 1 - a.right()) < SNAP:
            x = a.right() - self.width() + 1
        if abs(y - a.top()) < SNAP:
            y = a.top()
        elif abs(y + self.height() - 1 - a.bottom()) < SNAP:
            y = a.bottom() - self.height() + 1
        return QPoint(x, y)

    def _resize_by(self, edges, d, g0):
        g = QRect(g0)
        if self.s.get("auto_scale", True):  # 달력·시계가 잘리지 않는 크기까지만
            mw, mh = self._min_size()
        else:
            mw, mh = self.minimumSizeHint().width(), self.minimumSizeHint().height()
        if "L" in edges:
            g.setLeft(min(g0.left() + d.x(), g0.right() - mw))
        if "R" in edges:
            g.setRight(max(g0.right() + d.x(), g0.left() + mw))
        if "T" in edges:
            g.setTop(min(g0.top() + d.y(), g0.bottom() - mh))
        if "B" in edges:
            g.setBottom(max(g0.bottom() + d.y(), g0.top() + mh))
        self.setGeometry(g)

    def leaveEvent(self, e):
        if not self._op:
            self._edge_cursor(None)

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.ai and self.ai.isVisible():
            self.ai.dock_to(self)  # AI 패널이 붙어 있으면 같이 이동
        if self.isVisible():
            self.save_timer.start()

    def _place_corner(self):
        """크기 조절 손잡이와 🙈 버튼을 오른쪽 아래 구석에 겹쳐 놓기"""
        g = self.grip.sizeHint()
        self.grip.move(self.width() - g.width() - 4, self.height() - g.height() - 4)
        self.btn_peek.move(self.width() - g.width() - 6 - self.btn_peek.width(), self.height() - self.btn_peek.height() - 4)
        self.grip.raise_()
        self.btn_peek.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "btn_peek"):
            self._place_corner()
        self._autoscale()
        if getattr(self, "ai", None) and self.ai.isVisible():
            self.ai.dock_to(self)
        if self.isVisible():
            self.save_timer.start()

    # ---------- 계정 로그인 ----------
    def ai_setup(self, auto_pull=False):
        """AI 연결 도우미 (Gemini 무료 키 / Ollama 모델 자동 받기)"""
        self.s["ai_setup_shown"] = True
        self._setup = AISetupDialog(CFG, self._cfg_changed, auto_pull)
        self._setup.show()
        self._setup.raise_()

    def _on_link(self, url):
        if url.startswith("mail:"):  # 브리핑에서 메일 누르기 -> 메일 보기 창
            if rec := self.recs_by_id.get(url[5:]):
                self._view_rec(rec)
        elif url == "noise:":
            self.s["show_noise"] = not self.s.get("show_noise")
            self._render(self.last_data, notify=False)
        elif url == "pull:":
            self.ai_setup(auto_pull=True)
        elif url in ("acct:__engine__", "engine:"):
            self.ai_setup()
        elif url.startswith("acct:"):
            self._login(url[5:])

    def _clear_err(self, name):
        """로그인 성공한 계정의 오류 표시를 바로 지움 (분석이 끝나기 전이라도)"""
        d = self.last_data
        if d and any(e["name"] == name for e in d["errs"]):
            d["errs"] = [e for e in d["errs"] if e["name"] != name]
            if not d["recs"]:
                d["brief"] = {"headline": "로그인 완료 — 메일을 확인하고 있습니다…", "requests": [], "items": []}
            self._render_brief()
            self.status.setToolTip("")

    # ---------- AI 패널 ----------
    def _toggle_ai(self):
        if self.ai is None:
            self.ai = AIPanel(CFG, self.s, self._ai_context)
        if self.ai.isVisible():
            self.ai.hide()
        else:
            self.ai.show()
            self.ai.dock_to(self)
            self.ai.raise_()

    def _ai_context(self):
        """위젯 AI에게 같이 보내는 내 메일·일정 요약"""
        lines = []
        for r in sorted((self.last_data or {}).get("recs", []), key=lambda r: -r["ts"])[:40]:
            tag = ("안읽음 " if r["unread"] else "") + ("주고받은사람 " if r.get("contact") else "")
            lines.append(f"- [{r['account']}] {tag}{r['subject']} / {self._name(r['sender'])} / {r['summary']}"
                         + (f" / 할일: {r['action']}" if r["action"] else "")
                         + (f" / 기한: {r['deadline']}" if r["deadline"] else ""))
        evs = [f"- {e['date']} {e['time'] or '종일'} {e['title']}" for e in self.store.upcoming(30)]
        return ("메일(최근):\n" + ("\n".join(lines) or "- 없음") + "\n\n일정(30일):\n" + ("\n".join(evs) or "- 없음")
                + f"\n\n오늘: {QDate.currentDate().toString('yyyy-MM-dd')}")

    def _ai_ask(self, rec):
        if self.ai is None or not self.ai.isVisible():
            self._toggle_ai()
        self.ai.show_chat(f"이 메일에 대해:\n제목: {rec['subject']}\n보낸 사람: {rec['sender']}\n요약: {rec['summary']}\n\n질문: ")

    def _ai_draft(self, rec):
        """메일 원문을 불러와 AI가 답장 초안을 쓰고, 답장 창에 넣어서 열기"""
        acct = self._acct_of(rec)
        if not acct:
            return
        key = self.s.get("ai_engine") or "auto"
        local = rec["id"].split(":", 1)[1]
        self.status.setText("🤖 AI가 답장 초안을 쓰는 중…")

        def run():
            cl = make_client(acct)
            cl.open()
            try:
                m = cl.fetch_full(local)
            finally:
                cl.close()
            return m, draft_reply(CFG, key, m)

        def done(res):
            m, draft = res
            self.status.setText("🤖 답장 초안 완료 — 확인 후 보내세요")
            self._compose = ComposeDialog(acct, m, False, rec.get("url", ""), draft=draft, cfg=CFG,
                                          ai_key=self.s.get("ai_engine"))
            self._compose.show()

        self._draft_job = Job(run, done, lambda e: self.status.setText(escape("AI 초안 실패: " + friendly_error(e))))

    def _login(self, name):
        """계정 오류 클릭 -> 로그인 창 (아이디·비밀번호 입력, 연결 테스트)"""
        a = next((x for x in CFG["accounts"] if x["name"] == name), None)
        if a is None:
            return self.open_settings(1)
        dlg = AccountDialog(a, login=True)
        if not dlg.exec():
            return
        new = dict(dlg.value(), enabled=True)
        CFG["accounts"][CFG["accounts"].index(a)] = new
        tok = data(f"token_{name}.json")
        if new["type"] in ("gmail", "outlook") and tok.exists():
            tok.unlink()  # 브라우저 로그인을 다시 하도록
        self.fetcher.contacts.pop(name, None)
        self.status.setText("로그인 정보 저장 — 다시 확인 중…")
        self._cfg_changed()
        if self.dlg:
            self.dlg._acc_load()

    # ---------- 일정 ----------
    def _day_clicked(self, d, clear_cal=False):
        if clear_cal:
            self.cal.selected = None
            self.cal.update()
        self.sel_date = d
        self._render_sched()
        if d is not None and self.tabs.isTabVisible(3):
            self.tabs.setCurrentWidget(self.sched_page)

    def _sched_changed(self):
        self._render_sched()
        self._render_brief()

    def _add_event(self, ev=None):
        ev = dict(ev or {})
        ev.setdefault("date", (self.sel_date or QDate.currentDate()).toString("yyyy-MM-dd"))
        dlg = EventDialog(ev)
        if dlg.exec():
            self.store.add(dlg.value())
            self._sched_changed()

    def _edit_event(self, eid):
        ev = self.store.get(eid)
        if not ev:
            return
        dlg = EventDialog(ev, deletable=True)
        if dlg.exec():
            if dlg.deleted:
                self.store.delete(eid)
            else:
                self.store.update(eid, dlg.value())
            self._sched_changed()

    def _delete_event(self, eid):
        ev = self.store.get(eid)
        if ev and confirm("일정 삭제", f"'{ev['title']}' 일정을 삭제할까요?"):
            self.store.delete(eid)
            self._sched_changed()

    def _mail_to_event(self, r):
        """메일 → 일정 초안 (AI가 찾은 기한이 있으면 그 날짜)"""
        d = (guess_date(r.get("deadline_date", "")) or guess_date(r.get("deadline", ""))
             or QDate.currentDate().toString("yyyy-MM-dd"))
        memo = "\n".join(x for x in (f"[{r['account']}] {r['subject']}", r["summary"], r.get("url", "")) if x)
        return {"title": r["action"] or r["subject"], "date": d, "time": "", "memo": memo, "remind": 1440,
                "source": r.get("url", "")}

    def _render_sched(self):
        lst, tc, P = self.lst_sched, self.s["text_color"], palette(self.s)
        lst.clear()
        today = QDate.currentDate().toString("yyyy-MM-dd")
        if self.sel_date is not None:
            d = self.sel_date
            evs = self.store.on(d.toString("yyyy-MM-dd"))
            self.sched_title.setText(f"{d.month()}월 {d.day()}일 ({WEEK[d.dayOfWeek() - 1]}) 일정")
            self.btn_all.show()
        else:
            evs = self.store.upcoming(60)
            self.sched_title.setText("다가오는 일정 · 가까운 순")
            self.btn_all.hide()
        now = QDate.currentDate()
        for e in evs:
            qd = QDate.fromString(e["date"], "yyyy-MM-dd")
            dd = now.daysTo(qd)
            badge = "오늘" if dd == 0 else (f"D-{dd}" if dd > 0 else f"D+{-dd}")
            txt = f"{badge}   {qd.month()}/{qd.day()} ({WEEK[qd.dayOfWeek() - 1]})  {e['time'] or '종일'}  ·  {e['title']}"
            if e.get("memo"):
                txt += "\n" + e["memo"].splitlines()[0][:60]
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, e["id"])
            it.setForeground(QColor(P["green"] if dd == 0 else P["orange"] if 0 < dd <= 3 else tc))
            if 0 <= dd <= 3:
                f = QFont(lst.font())
                f.setBold(True)
                it.setFont(f)
            it.setToolTip("더블클릭: 수정 / 우클릭: 수정·삭제")
            lst.addItem(it)
        if not evs:
            it = QListWidgetItem("일정이 없습니다.\n달력 날짜를 더블클릭하거나 ＋ 추가를 누르세요.")
            it.setFlags(Qt.NoItemFlags)
            it.setForeground(dim(tc))
            lst.addItem(it)
        n = len(self.store.on(today))
        nxt = next((e for e in self.store.upcoming(60) if e["date"] > today), None)
        self.tabs.setTabText(3, f"일정 오늘 {n}" if n else
                             (f"일정 D-{now.daysTo(QDate.fromString(nxt['date'], 'yyyy-MM-dd'))}" if nxt else "일정"))
        self.cal.update()

    # ---------- 메일 표시 ----------
    @staticmethod
    def _name(sender):
        return re.sub(r"<.*?>", "", sender).strip().strip('"') or sender

    def _fill(self, lst, recs, multi):
        P = palette(self.s)
        color = {"urgent": P["red"], "important": P["orange"], "low": P["low"]}
        lst.clear()
        for r in recs:
            acct = f"[{r['account']}] " if multi else ""
            who = ("👤 " if r.get("contact") else "") + ("🌐 " if r.get("foreign") else "") + self._name(r["sender"])
            txt = f"{ICON[r['priority']]} {r['subject']}\n{acct}{who} · {r['summary']}"
            if r["action"]:
                txt += f"\n→ {r['action']}" + (f" (기한: {r['deadline']})" if r["deadline"] else "")
            if self.marks.get(r["id"]):
                txt = "⭐ " + txt
            it = QListWidgetItem(txt)
            it.setForeground(QColor(color.get(r["priority"], self.s["text_color"])))
            if r["unread"]:  # 안 읽은 메일은 굵게
                f = QFont(lst.font())
                f.setBold(True)
                it.setFont(f)
            it.setData(Qt.UserRole, r["url"])
            it.setData(Qt.UserRole + 1, r["id"])
            tip = ("👤 주고받은 적 있는 사람\n" if r.get("contact") else "") + \
                  ("🌐 외국어 메일 (요약은 한국어, 열면 자동 번역)\n" if r.get("foreign") else "")
            it.setToolTip(f"{tip}{r['account']} | {r['category']} | {r['date']}\n더블클릭: 메일 열기 / 우클릭: 답장·중요·일정")
            lst.addItem(it)

    def _open(self, item):
        """기본 브라우저(Chrome·Edge 등 Windows 기본값)로 메일함 열기"""
        if url := item.data(Qt.UserRole):
            webbrowser.open(url)

    def _acct_of(self, rec):
        name = rec["id"].split(":", 1)[0]
        return next((a for a in CFG["accounts"] if a["name"] == name), None)

    # ---------- 메모 탭 ----------
    def _memo_new(self):
        self.notes.new()
        self._memo_refresh(select=self.notes.notes[-1]["id"])

    def _memo_refresh(self, changed_id=None, select=None):
        """스티커 메모 목록 다시 그리기 (스티커에서 고친 내용도 반영)"""
        cur = select or self.memo_id
        self.lst_memo.blockSignals(True)
        self.lst_memo.clear()
        for n in reversed(self.notes.notes):
            first = (n.get("plain") or "").strip().splitlines()
            it = QListWidgetItem(("📌 " if n.get("top") else "") + (first[0][:40] if first else "(빈 메모)")
                                 + ("" if n.get("visible", True) else "   · 숨김"))
            it.setData(Qt.UserRole, n["id"])
            it.setForeground(QColor(n.get("color", "#fff7b1")))
            self.lst_memo.addItem(it)
            if n["id"] == cur:
                self.lst_memo.setCurrentItem(it)
        self.lst_memo.blockSignals(False)
        self.tabs.setTabText(4, f"메모 {len(self.notes.notes)}" if self.notes.notes else "메모")
        if select:
            self._memo_select(self.lst_memo.currentItem())
        elif changed_id and changed_id == self.memo_id and not self.memo_edit.hasFocus():
            self._memo_load(changed_id)
        if self.memo_id and not any(n["id"] == self.memo_id for n in self.notes.notes):
            self.memo_id = None
            self._memo_load(None)

    def _memo_select(self, item):
        self.memo_id = item.data(Qt.UserRole) if item else None
        self._memo_load(self.memo_id)

    def _memo_load(self, nid):
        n = next((x for x in self.notes.notes if x["id"] == nid), None)
        self.memo_edit.blockSignals(True)
        self.memo_edit.setHtml(n.get("html", "") if n else "")
        self.memo_edit.setEnabled(n is not None)
        self.memo_edit.blockSignals(False)

    def _memo_typed(self):
        if self.memo_id:
            self.notes.set_html(self.memo_id, self.memo_edit.toHtml(), self.memo_edit.toPlainText())

    def _view(self, item, reply=False):
        """위젯 안에서 메일 열기 (HTML·사진·첨부 + 답장)"""
        rec = self.recs_by_id.get(item.data(Qt.UserRole + 1))
        if rec and self._acct_of(rec):
            return self._view_rec(rec, reply)
        self._open(item)

    def _view_rec(self, rec, reply=False):
        acct = self._acct_of(rec)
        if not acct:
            return webbrowser.open(rec.get("url") or "about:blank")
        if self.viewer is None:  # 메일 보기 창은 하나만: 다른 메일을 누르면 같은 창에 표시
            self.viewer = MailViewer(on_read=self._on_read, on_star=self._mark, cfg=CFG,
                                     on_event=lambda r: self._add_event(self._mail_to_event(r)))
        v = self.viewer
        v.load(acct, dict(rec, marked=self._is_marked(rec)), CFG["mail"].get("mark_read", True), self.s.get("ai_engine"))
        v.pending_reply = reply  # 메일을 다 불러오면 답장 창 열기

    def _on_read(self, rec):
        """메일을 열어 읽었을 때: 위젯 목록에서도 '읽음'으로"""
        if r := self.recs_by_id.get(rec["id"]):
            r["unread"] = False
            self._render(self.last_data, notify=False)

    def _mark_all_read(self):
        """Gmail처럼 안 읽은 메일 한 번에 읽음 처리 (메일함에도 반영)"""
        unread = [r for r in (self.last_data or {}).get("recs", []) if r["unread"]]
        if not unread:
            return self.status.setText("안 읽은 메일이 없습니다")
        if not confirm("모두 읽음", f"안 읽은 메일 {len(unread)}통을 모두 읽음으로 표시할까요?\n"
                                   "(메일함에도 읽음으로 표시됩니다)"):
            return
        groups = {}
        for r in unread:
            name, local = r["id"].split(":", 1)
            groups.setdefault(name, []).append(local)
        self.btn_allread.setEnabled(False)
        self.status.setText("모두 읽음 처리 중…")

        def run():
            done, errs = set(), []
            for name, ids in groups.items():
                acct = next((a for a in CFG["accounts"] if a["name"] == name), None)
                if not acct:
                    continue
                try:
                    cl = make_client(acct)
                    cl.open(readonly=False)
                    try:
                        cl.mark_read_many(ids)
                    finally:
                        cl.close()
                    done.add(name)
                except Exception as e:
                    errs.append(f"{acct.get('label', name)}: {friendly_error(e)}")
            return done, errs

        def ok(res):
            done, errs = res
            for r in unread:
                if r["id"].split(":", 1)[0] in done:
                    r["unread"] = False
            self.btn_allread.setEnabled(True)
            self._render(self.last_data, notify=False)
            if errs:
                self.status.setText(escape("일부 실패: " + "; ".join(errs)))

        def fail(e):
            self.btn_allread.setEnabled(True)
            self.status.setText(escape(friendly_error(e)))
        self._allread_job = Job(run, ok, fail)

    def _set_read(self, rec):
        acct = self._acct_of(rec)
        local = rec["id"].split(":", 1)[1]

        def run():
            cl = make_client(acct)
            cl.open(readonly=False)
            try:
                cl.mark_read(local)
            finally:
                cl.close()
        self._jobs = [Job(run, lambda _: self._on_read(rec), lambda e: self.status.setText(escape(friendly_error(e))))]

    def _is_marked(self, rec):
        m = self.marks.get(rec["id"])
        return m if m is not None else bool(rec.get("contact") or rec["priority"] == "urgent")

    def _mark(self, rec, on):
        """중요로 옮기기/빼기: 위젯에 기억 + 메일함에도 별표(⭐)"""
        self.marks[rec["id"]] = on
        self.marks = dict(list(self.marks.items())[-500:])  # 최근 500개만 기억
        data("marks.json").write_text(json.dumps(self.marks), encoding="utf-8")
        if self.last_data:
            self._render(self.last_data, notify=False)
        acct, local = self._acct_of(rec), rec["id"].split(":", 1)[1]

        def run():
            cl = make_client(acct)
            cl.open(readonly=False)
            try:
                cl.set_star(local, on)
            finally:
                cl.close()
        if acct:
            self._star_job = Job(run, None, lambda e: self.status.setText(escape("별표 동기화 실패: " + friendly_error(e))))

    def _render(self, data, notify=True):
        self.last_data = data
        self.recs_by_id = {r["id"]: r for r in data["recs"]}
        # 안 읽은 메일이 항상 위로
        recs = sorted(data["recs"], key=lambda r: (not r["unread"], PRIO_ORDER[r["priority"]], -r["ts"]))
        all_unread = [r for r in recs if r["unread"]]
        noise = [r for r in all_unread if is_noise(r)]  # 광고·뉴스레터·SNS 등
        unread = all_unread if self.s.get("show_noise") else [r for r in all_unread if not is_noise(r)]
        # 중요: 주고받은 사람 메일 + AI 긴급 + 내가 '중요로 옮기기' 한 메일 (빼기 한 메일, 광고 제외)
        imp = [r for r in recs if self._is_marked(r) and (self.marks.get(r["id"]) or not is_noise(r))]
        multi = data["n_accts"] > 1
        self._fill(self.lst_unread, unread, multi)
        self._fill(self.lst_imp, imp, multi)
        self.tabs.setTabText(1, f"중요 {len(imp)}")
        self.tabs.setTabText(2, f"안 읽음 {len(unread)}")
        hid = (f" · <a href='noise:' style='color:{palette(self.s)['accent']}; text-decoration:none'>"
               + (f"광고·뉴스 {len(noise)}통 숨기기" if self.s.get("show_noise") else f"광고·뉴스 {len(noise)}통 숨김 (보기)")
               + "</a>") if noise else ""
        self.unread_title.setText(f"안 읽음 {len(unread)}통{hid}")
        self.btn_allread.setVisible(bool(all_unread))
        self.btn_unread.setText(f"✉ {len(unread)}")
        self.btn_unread.setVisible(bool(unread))
        self.tray.setIcon(app_icon(len(unread)))
        self.tray.setToolTip(f"메일 위젯 — 안 읽음 {len(unread)}통")
        errs, red = data["errs"], palette(self.s)["red"]
        n_err = sum("error" in r for r in recs)
        txt = time.strftime("업데이트 %H:%M") + (f" · 분석 실패 {n_err}건" if n_err else "")
        acct_errs = [e for e in errs if e["name"] != "__engine__"]
        if acct_errs:
            txt += (f" · <a href='acct:{acct_errs[0]['name']}' style='color:{red}; text-decoration:none'>"
                    f"계정 오류 {len(acct_errs)} (클릭해서 로그인)</a>")
        if len(acct_errs) < len(errs):
            txt += f" · <a href='engine:' style='color:{red}; text-decoration:none'>AI 연결 필요</a>"
        self.status.setText(txt)
        self.status.setToolTip("\n".join(f"{e['label']}: {friendly_error(e['msg'])}" for e in errs))
        self._render_brief()

        # 새로 들어온 안 읽은 긴급 메일 알림 (첫 실행 제외)
        if not notify:
            return
        urgent = {r["id"]: r for r in unread if r["priority"] == "urgent"}
        if self.known_urgent is not None:
            for mid in urgent.keys() - self.known_urgent:
                self._notify("긴급 메일", f"{urgent[mid]['subject']}\n{urgent[mid]['summary']}")
        self.known_urgent = set(urgent)

    def _render_brief(self):
        """브리핑: 확인 필요 → 📌 나에게 요청된 일 → 오늘 일정 → 📨 메일 요약(계정별). 메일을 누르면 메일 보기 창"""
        P, tc = palette(self.s), self.s["text_color"]
        soft = dim(tc, 215).name(QColor.HexArgb)   # 요약 글: 제목보다 살짝 연하게 (회색처럼 흐리지 않게)
        faint = dim(tc, 140).name(QColor.HexArgb)

        def sec(title, color):
            return f"<p style='margin:14px 0 4px 0; color:{color}'><b>{title}</b></p>"

        evs = self.store.on(QDate.currentDate().toString("yyyy-MM-dd"))
        sched = sec("📅 오늘 일정", P["green"]) + (
            "".join(f"<p style='margin:2px 0 2px 10px'>{escape(e['time'] or '종일')}  ·  {escape(e['title'])}</p>"
                    for e in evs) or f"<p style='margin:2px 0 2px 10px; color:{faint}'>일정 없음</p>")
        d = self.last_data
        if d is None:
            self.brief.setHtml(sched + "<p>메일 불러오는 중…</p>")
            return
        b, errs = d["brief"], d["errs"]
        if not d["n_accts"]:
            headline = "메일 계정이 없습니다. 우클릭 → 설정 → 메일 계정에서 추가하세요."
        elif any(e["name"] != "__engine__" for e in errs) and not d["recs"]:
            headline = "메일에 로그인하지 못했습니다. 아래 계정을 클릭해서 로그인하세요."
        else:
            headline = b["headline"]
        h = f"<p style='margin:2px 0 6px 0'><b><big>{escape(headline)}</big></b></p>"
        if errs:  # 클릭하면 로그인 창 / AI 연결
            items = "".join(
                ((f"<p style='margin:2px 0 0 10px'><a href='pull:' style='color:{P['red']}'><b>⬇ AI 모델 자동 받기 (클릭 한 번)</b></a></p>"
                  if e.get("pull") else
                  f"<p style='margin:2px 0 0 10px'><a href='engine:' style='color:{P['red']}'><b>🧠 AI 연결하기 (설치 없이 무료 Gemini 가능)</b></a></p>")
                 if e["name"] == "__engine__" else
                 f"<p style='margin:2px 0 0 10px'><a href='acct:{e['name']}' style='color:{P['red']}'><b>🔑 {escape(e['label'])} 로그인하기</b></a></p>")
                + f"<p style='margin:0 0 6px 10px; color:{soft}'>{escape(friendly_error(e['msg']))}</p>" for e in errs)
            h += sec("⚠ 확인 필요", P["red"]) + items

        reqs = b.get("requests") or []
        if reqs:
            rows = ""
            for q in reqs:
                dl = f"  <span style='color:{P['red']}'>· {escape(q['deadline'])}</span>" if q.get("deadline") else ""
                body = f"<b>{escape(q.get('who', ''))}</b>  {escape(q.get('what', ''))}{dl}"
                if q.get("id") in self.recs_by_id:
                    body = f"<a href='mail:{q['id']}' style='color:{tc}; text-decoration:none'>{body}</a>"
                rows += f"<p style='margin:3px 0 3px 10px'>▸ {body}</p>"
            h += sec("📌 나에게 요청된 일", P["orange"]) + rows
        h += sched

        # 메일 요약: 광고·뉴스 제외, 안 읽은 것 먼저, 계정별로 묶기
        cutoff = (time.time() - CFG["mail"]["brief_days"] * 86400) * 1000
        mails = [r for r in d["recs"] if not is_noise(r) and (r["unread"] or r["ts"] >= cutoff)]
        mails.sort(key=lambda r: (not r["unread"], -r["ts"]))
        h += sec("📨 메일 요약", P["accent"])
        if not mails:
            h += f"<p style='margin:2px 0 2px 10px; color:{faint}'>확인할 메일이 없습니다</p>"
        emails = {a.get("label", a["name"]): a.get("email") or a.get("user") or "" for a in CFG["accounts"]}
        groups = {}
        for r in mails[:30]:
            groups.setdefault(r["account"], []).append(r)
        for acct, rs in groups.items():
            if len(groups) > 1 or d["n_accts"] > 1:
                addr = emails.get(acct, "")
                h += (f"<p style='margin:10px 0 4px 0; color:{faint}'>📮 <b>{escape(acct)}</b>"
                      + (f"  {escape(addr)}" if addr and addr != acct else "") + f"  · {len(rs)}통</p>")
            for r in rs:
                t = datetime.fromtimestamp(r["ts"] / 1000)
                when = t.strftime("%H:%M") if t.date() == datetime.now().date() else t.strftime("%m/%d")
                bar = P["accent"] if r["unread"] else faint
                new = f"<span style='color:{P['accent']}'>● </span>" if r["unread"] else ""
                summ = escape(r["summary"]).replace("\n", "<br>") if r["summary"] else ""
                h += (f"<table width='100%' cellspacing='0' cellpadding='0' style='margin:4px 0 8px 0'><tr>"
                      f"<td width='3' bgcolor='{bar}'></td><td style='padding:1px 0 1px 9px'>"
                      f"<a href='mail:{r['id']}' style='color:{tc}; text-decoration:none'>"
                      f"{new}<b>{escape(self._name(r['sender']))}</b>"
                      f"<span style='color:{faint}'>  {when}</span><br>{escape(r['subject'])}</a>"
                      + (f"<br><span style='color:{soft}'>{summ}</span>" if summ else "")
                      + "</td></tr></table>")
        self.brief.setHtml(h)

def _cleanup():
    """쌓이는 파일 정리: 로그 1MB 넘으면 뒤쪽 200KB만 남김, 지난 실행의 임시 메일 파일 삭제"""
    import glob, os, tempfile
    log = data("log.txt")
    try:
        if log.exists() and log.stat().st_size > 1_000_000:
            log.write_bytes(log.read_bytes()[-200_000:])
    except OSError:
        pass
    for f in glob.glob(os.path.join(tempfile.gettempdir(), "mailwidget_*.html")):
        try:
            os.remove(f)
        except OSError:
            pass


def main():
    _cleanup()
    if sys.stdout is None:  # 아이콘(콘솔 없음)으로 실행할 때 오류를 log.txt로
        sys.stdout = sys.stderr = open(data("log.txt"), "a", encoding="utf-8", buffering=1)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())

    sock = QLocalSocket()  # 이미 실행 중이면 기존 창만 띄우고 종료
    sock.connectToServer(APP_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        print("이미 실행 중인 위젯을 앞으로 가져왔습니다. (새 버전을 실행하려면 트레이에서 '종료' 후 다시 실행)")
        return
    QLocalServer.removeServer(APP_KEY)
    server = QLocalServer()
    server.listen(APP_KEY)

    w = Widget()
    app.installEventFilter(w)  # 창 이동·테두리 크기 조절
    w.show()

    def _show_existing():
        server.nextPendingConnection()
        w.show()
        w.raise_()
        w.activateWindow()

    server.newConnection.connect(_show_existing)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
