"""AI 패널: [Claude] [ChatGPT] [Gemini] 웹사이트 + [위젯 AI] (메일·일정을 알고 대답하는 채팅)
- 웹사이트 탭: 내 계정으로 로그인해서 그대로 사용 (로그인 상태 저장, API 키·추가 요금 없음)
- 위젯 AI 탭 : 설정의 API 키/Ollama로 대화. 오늘 메일·일정을 함께 보내 "할 일 정리" 같은 질문 가능
- 위젯 옆에 붙어서 같이 움직임 (떼어서 따로 둘 수도 있음)"""
import os, re, subprocess, time, webbrowser
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from engines import make_engine, pick_engine
from mail_sources import friendly_error
from paths import data
from ui_parts import Job, app_icon

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEB = True
except Exception:
    WEB = False

SITES = [("Claude", "https://claude.ai"), ("ChatGPT", "https://chatgpt.com"), ("Gemini", "https://gemini.google.com")]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36")
CHAT_ENGINES = [("auto", "자동 (요약 엔진과 같게)"), ("gemini", "Gemini"), ("ollama", "Ollama (로컬)"),
                ("anthropic", "Claude API"), ("openai", "OpenAI API"), ("lmstudio", "LM Studio")]
SYS_CHAT = ("너는 사용자의 메일·일정 비서다. 한국어로 짧고 명확하게 답한다. "
            "메일·일정 정보가 주어지면 그것을 근거로 답하고, 모르는 것은 지어내지 않는다.")
SYS_DRAFT = ("너는 이메일 답장 작성 비서다. 받은 메일에 대한 답장 본문만 한국어로 쓴다(원문 언어가 영어면 영어로). "
             "인사-핵심-마무리 순서로 간결하게, 서명과 제목은 쓰지 않는다. 확인이 필요한 부분은 [  ]로 비워 둔다.")

_profile = None


def browser_exe():
    """Chrome(없으면 Edge) 실행 파일"""
    env = os.environ.get
    for p in (rf"{env('PROGRAMFILES', '')}\Google\Chrome\Application\chrome.exe",
              rf"{env('PROGRAMFILES(X86)', '')}\Google\Chrome\Application\chrome.exe",
              rf"{env('LOCALAPPDATA', '')}\Google\Chrome\Application\chrome.exe",
              rf"{env('PROGRAMFILES(X86)', '')}\Microsoft\Edge\Application\msedge.exe",
              rf"{env('PROGRAMFILES', '')}\Microsoft\Edge\Application\msedge.exe"):
        if p and os.path.exists(p):
            return p
    return None


def open_app_window(url, geom=None):
    """내 Chrome을 주소창 없는 '앱 창'으로 열기 → 내 Chrome 로그인(Google 포함)이 그대로 쓰임"""
    exe = browser_exe()
    if not exe:
        return webbrowser.open(url)
    args = [exe, f"--app={url}"]
    if geom:
        x, y, w, h = geom
        args += [f"--window-position={x},{y}", f"--window-size={w},{h}"]
    subprocess.Popen(args)


def profile():
    """AI 사이트 전용 브라우저 프로필 (로그인·쿠키를 데이터 폴더에 저장)"""
    global _profile
    if _profile is None:
        _profile = QWebEngineProfile("mailwidget_ai")
        _profile.setPersistentStoragePath(str(data("web_profile")))
        _profile.setCachePath(str(data("web_cache")))
        _profile.setHttpCacheMaximumSize(50 * 1024 * 1024)  # 웹 캐시 최대 50MB
        _profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        _profile.setHttpUserAgent(UA)
        _profile.downloadRequested.connect(
            lambda d: (d.setDownloadDirectory(str(Path.home() / "Downloads")), d.accept()))
    return _profile


if WEB:
    class SitePage(QWebEnginePage):
        """로그인 팝업(새 창)도 열리도록"""
        def __init__(self, prof, parent=None):
            super().__init__(prof, parent)
            self.popups = []

        def javaScriptConsoleMessage(self, *a):  # 사이트의 콘솔 경고는 표시하지 않음
            pass

        def createWindow(self, wtype):
            v = QWebEngineView()
            page = SitePage(self.profile(), v)
            v.setPage(page)
            v.setWindowTitle("로그인")
            v.setWindowIcon(app_icon())
            v.resize(520, 700)
            page.windowCloseRequested.connect(v.close)
            v.show()
            self.popups = [p for p in self.popups if p.isVisible()] + [v]
            return page


class SiteTab(QWidget):
    """웹사이트 탭: 처음엔 시작 화면 → [Chrome 앱 창으로 열기(권장)] 또는 [위젯 안에서 열기]. 고른 방식은 기억"""
    def __init__(self, name, url, s=None):
        super().__init__()
        self.name, self.url, self.view, self.s = name, url, None, s if s is not None else {}
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.btns = {k: QPushButton(t) for k, t in
                     (("back", "←"), ("fwd", "→"), ("reload", "⟳"), ("home", "🏠"),
                      ("ext", "🪟 Chrome 앱 창으로 열기"))}
        self.btns["ext"].setToolTip("내 Chrome으로 열기: Google 로그인 가능, 이미 로그인돼 있으면 바로 사용")
        for k in ("back", "fwd", "reload", "home"):
            self.btns[k].setFixedWidth(34)
            bar.addWidget(self.btns[k])
        bar.addStretch()
        bar.addWidget(self.btns["ext"])
        self.lay.addLayout(bar)
        self.note = QLabel("Google 계정 로그인은 여기서 막힙니다 → 이메일 주소로 로그인하거나 [🪟 Chrome 앱 창으로 열기]",
                           wordWrap=True)
        self.note.setStyleSheet("color:#777; font-size:9pt;")
        self.lay.addWidget(self.note)
        # 시작 화면
        self.start = QWidget()
        sv = QVBoxLayout(self.start)
        sv.addStretch()
        t = QLabel(f"<div style='font-size:15pt'><b>{name}</b></div>", alignment=Qt.AlignCenter)
        b_app = QPushButton(f"🪟  Chrome 앱 창으로 열기  (권장)")
        b_app.setMinimumHeight(44)
        b_app.setStyleSheet("font-size:11pt; font-weight:bold;")
        d_app = QLabel("내 Chrome의 로그인을 그대로 씁니다. Google 계정 로그인도 됩니다.\n위젯 옆 이 자리에 주소창 없는 창으로 열립니다.",
                       alignment=Qt.AlignCenter, wordWrap=True)
        b_in = QPushButton("위젯 안에서 열기  (이메일 주소로 로그인)")
        d_in = QLabel("Google 계정 로그인은 Google 정책으로 막힙니다.\n이메일을 입력하면 메일로 온 코드로 로그인할 수 있습니다.",
                      alignment=Qt.AlignCenter, wordWrap=True)
        self.remember = QCheckBox("다음부터 이 방식으로 바로 열기")
        for w in (d_app, d_in):
            w.setStyleSheet("color:#888; font-size:9pt;")
        for w in (t, b_app, d_app, b_in, d_in):
            sv.addWidget(w)
        sv.addWidget(self.remember, 0, Qt.AlignCenter)
        sv.addStretch()
        self.lay.addWidget(self.start, 1)
        b_app.clicked.connect(lambda *_: self._choose("app"))
        b_in.clicked.connect(lambda *_: self._choose("inside"))
        for k in ("back", "fwd", "reload", "home"):
            self.btns[k].setVisible(False)
        self.note.setVisible(False)
        self.btns["ext"].clicked.connect(lambda *_: self._external())

    def _external(self):
        """패널 자리에 Chrome 앱 창을 띄움"""
        win = self.window()
        g = win.frameGeometry()
        open_app_window(self.url, (g.x(), g.y(), g.width(), g.height()))

    def _choose(self, mode):
        if self.remember.isChecked():
            self.s.setdefault("ai_site_mode", {})[self.name] = mode
        if mode == "app":
            self._external()
        else:
            self._inside()

    def showEvent(self, e):
        super().showEvent(e)
        mode = self.s.get("ai_site_mode", {}).get(self.name)
        if mode == "inside" and self.view is None:
            self._inside()
        elif mode == "app" and not getattr(self, "_opened", False):
            self._opened = True
            self._external()

    def _inside(self):
        if self.view is None:
            self.start.setVisible(False)
            self.note.setVisible(True)
            for k in ("back", "fwd", "reload", "home"):
                self.btns[k].setVisible(True)
            self.view = QWebEngineView()
            page = SitePage(profile(), self.view)
            self.view.setPage(page)
            st = page.settings()
            for attr in ("JavascriptCanAccessClipboard", "JavascriptCanPaste"):
                if hasattr(QWebEngineSettings, attr):
                    st.setAttribute(getattr(QWebEngineSettings, attr), True)
            self.lay.addWidget(self.view, 1)
            self.btns["back"].clicked.connect(lambda *_: self.view.back())
            self.btns["fwd"].clicked.connect(lambda *_: self.view.forward())
            self.btns["reload"].clicked.connect(lambda *_: self.view.reload())
            self.btns["home"].clicked.connect(lambda *_: self.view.setUrl(QUrl(self.url)))
            self.view.setUrl(QUrl(self.url))


class ChatTab(QWidget):
    """위젯 AI: 메일·일정을 알고 대답하는 채팅"""
    def __init__(self, cfg, s, get_context):
        super().__init__()
        self.cfg, self.s, self.get_context, self.history, self.busy = cfg, s, get_context, [], False
        self.eng = QComboBox()
        for k, n in CHAT_ENGINES:
            self.eng.addItem(n, k)
        default = s.get("ai_engine") or "auto"
        self.eng.setCurrentIndex(max(0, self.eng.findData(default)))
        self.eng.currentIndexChanged.connect(lambda *_: s.__setitem__("ai_engine", self.eng.currentData()))
        self.ctx = QCheckBox("내 메일·일정 함께 보내기")
        self.ctx.setChecked(s.get("ai_ctx", True))
        self.ctx.toggled.connect(lambda on: s.__setitem__("ai_ctx", on))
        top = QHBoxLayout()
        top.addWidget(QLabel("AI"))
        top.addWidget(self.eng, 1)
        top.addWidget(self.ctx)
        quick = QHBoxLayout()
        for text, q in (("오늘 메일 정리", "오늘 받은 메일을 중요한 것 위주로 정리해줘."),
                        ("할 일 뽑기", "메일과 일정에서 내가 해야 할 일을 기한 순으로 뽑아줘."),
                        ("답장 필요한 메일", "답장이 필요한 메일만 골라서 누구에게 무엇을 답해야 하는지 알려줘.")):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, q=q: self.ask(q))
            quick.addWidget(b)
        self.log = QTextBrowser(openExternalLinks=True)
        self.inp = QPlainTextEdit(placeholderText="질문을 입력하세요 (Ctrl+Enter로 보내기)")
        self.inp.setFixedHeight(80)
        self.send_btn, clear = QPushButton("보내기"), QPushButton("대화 지우기")
        row = QHBoxLayout()
        row.addWidget(clear)
        row.addStretch()
        row.addWidget(self.send_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(quick)
        lay.addWidget(self.log, 1)
        lay.addWidget(self.inp)
        lay.addLayout(row)
        self.send_btn.clicked.connect(lambda *_: self.ask(self.inp.toPlainText()))
        clear.clicked.connect(lambda *_: (self.history.clear(), self.log.clear()))
        QShortcut(QKeySequence("Ctrl+Return"), self.inp, activated=lambda: self.ask(self.inp.toPlainText()))
        self.log.setHtml("<p style='color:#888'>메일·일정을 바탕으로 질문할 수 있습니다. 위 버튼을 눌러 보세요.</p>")

    def _add(self, who, text, color):
        body = escape(text).replace("\n", "<br>")
        self.log.append(f"<p><b style='color:{color}'>{who}</b><br>{body}</p>")

    def prefill(self, text):
        self.inp.setPlainText(text)
        self.inp.setFocus()
        self.inp.moveCursor(QTextCursor.End)

    def ask(self, q):
        q = q.strip()
        if not q or self.busy:
            return
        self.busy = True
        self.inp.clear()
        self._add("나", q, "#1a73e8")
        ctx = self.get_context() if self.ctx.isChecked() else ""
        past = "\n".join(f"{'사용자' if r == 'user' else 'AI'}: {t}" for r, t in self.history[-6:])
        prompt = (f"[내 메일·일정]\n{ctx}\n\n" if ctx else "") + (f"[이전 대화]\n{past}\n\n" if past else "") + f"[질문]\n{q}"
        self.history.append(("user", q))
        key = self.eng.currentData()
        self.send_btn.setEnabled(False)
        self.send_btn.setText("생각 중…")

        def run():
            eng, name, switched = pick_engine(self.cfg, key)
            ans = re.sub(r"(?s)<think>.*?</think>", "", eng.chat(SYS_CHAT, prompt)).strip()
            return ans, name, switched

        def done(res):
            ans, name, switched = res
            self.history.append(("ai", ans))
            note = f"  (고른 엔진을 쓸 수 없어 {name}로 답했습니다)" if switched else ""
            self._add(f"AI · {name}{note}", ans, "#1a8f45")
            self._idle()

        def fail(e):
            self._add("오류", friendly_error(e), "#d93025")
            self._idle()
        self._job = Job(run, done, fail)

    def _idle(self):
        self.busy = False
        self.send_btn.setEnabled(True)
        self.send_btn.setText("보내기")


def draft_reply(cfg, key, m):
    """받은 메일(m)에 대한 답장 초안 (AI)"""
    eng = pick_engine(cfg, key)[0]
    user = f"보낸 사람: {m['sender']}\n제목: {m['subject']}\n\n{(m.get('text') or '')[:6000]}"
    return re.sub(r"(?s)<think>.*?</think>", "", eng.chat(SYS_DRAFT, user)).strip()


class AIPanel(QWidget):
    """AI 패널 창 (일반 창: 크기 조절·Windows 창 분할 가능). 기본은 위젯 옆에 붙어서 같이 움직임"""
    def __init__(self, cfg, s, get_context):
        super().__init__(None)
        self.s, self.docked, self._own_until, self.widget = s, s.get("ai_docked", True), 0, None
        self.setWindowTitle("AI 도우미")
        self.setWindowIcon(app_icon())
        self.resize(s.get("ai_w", 480), 760)
        self.tabs = QTabWidget()
        self.sites = []
        if WEB:
            for name, url in SITES:
                t = SiteTab(name, url, s)
                self.sites.append(t)
                self.tabs.addTab(t, name)
        self.chat = ChatTab(cfg, s, get_context)
        self.tabs.addTab(self.chat, "🤖 위젯 AI")
        if not WEB:
            self.tabs.addTab(QLabel("웹 엔진(QtWebEngine)이 없어 사이트 탭을 쓸 수 없습니다."), "안내")
        self.tabs.setCurrentIndex(min(s.get("ai_tab", 0), self.tabs.count() - 1))
        self.tabs.currentChanged.connect(lambda i: s.__setitem__("ai_tab", i))
        self.dock_btn = QPushButton()
        self.dock_btn.setCheckable(True)
        self.dock_btn.toggled.connect(self._set_dock)
        self.dock_btn.setChecked(self.docked)
        self._dock_text()
        top = QHBoxLayout()
        top.addStretch()
        top.addWidget(self.dock_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addLayout(top)
        lay.addWidget(self.tabs, 1)

    def _dock_text(self):
        self.dock_btn.setText("📎 위젯 옆에 붙음" if self.docked else "📎 위젯 옆에 붙이기")

    def _set_dock(self, on):
        self.docked = self.s["ai_docked"] = on
        self._dock_text()
        if on and self.widget:
            self.dock_to(self.widget)

    def dock_to(self, w):
        """위젯 오른쪽(공간이 없으면 왼쪽)에 같은 높이로 붙이기"""
        self.widget = w
        if not self.docked or not self.isVisible():
            return
        a = (w.screen() or QApplication.primaryScreen()).availableGeometry()
        fw = self.frameGeometry().width() or self.width()
        x = w.frameGeometry().right() + 6
        if x + fw > a.right():
            x = w.frameGeometry().left() - fw - 6
        self._own_until = time.time() + 0.6
        title = self.frameGeometry().height() - self.height()
        self.move(max(a.left(), x), w.y())
        self.resize(self.width(), max(400, w.height() - max(0, title)))

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.isVisible() and self.docked and time.time() > self._own_until:  # 사용자가 직접 옮기면 떼어짐
            self.dock_btn.setChecked(False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.s["ai_w"] = self.width()

    def show_chat(self, text=""):
        self.tabs.setCurrentWidget(self.chat)
        if text:
            self.chat.prefill(text)
