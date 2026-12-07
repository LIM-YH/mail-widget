"""대화상자: 일정 입력, 메일 계정 추가/수정, 설정(모양·계정·요약 엔진)"""
import os

from PySide6.QtCore import QDate, QObject, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFontComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSlider, QSpinBox,
                               QTabWidget, QTimeEdit, QVBoxLayout, QWidget)

import webbrowser

from engines import OllamaEngine, _ollama_exe, make_engine
from mail_sources import GmailClient, ImapClient, OutlookClient, friendly_error
from paths import DATA_DIR, KR_SERVICE, VERSION, credentials_path, data, get_keyring
from ui_parts import THEMES, Job, app_icon

REMIND = [("알림 없음", -1), ("정시", 0), ("10분 전", 10), ("30분 전", 30), ("1시간 전", 60), ("하루 전", 1440)]

# 메일 종류: 서버·포트·웹메일 주소는 자동. 사용자는 메일 주소와 비밀번호만 입력
PROVIDERS = [
    {"name": "Gmail", "domains": ["gmail.com", "googlemail.com", "yonsei.ac.kr"], "host": "imap.gmail.com", "smtp": "smtp.gmail.com",
     "web": "https://mail.google.com", "app_pw": "https://myaccount.google.com/apppasswords",
     "steps": "Gmail은 2단계 인증을 쓰는 계정이면 실제 비밀번호로 로그인할 수 없습니다(Google 보안 정책).\n"
              "① 아래 [앱 비밀번호 만들기]를 누르고 Google에 로그인\n"
              "② 앱 이름에 '메일위젯'을 입력하고 [만들기]\n"
              "③ 나온 16자리(예: abcd efgh ijkl mnop)를 복사해서 비밀번호 칸에 붙여넣기\n"
              "※ 학교·회사 Google 계정(예: @yonsei.ac.kr)은 관리자가 IMAP·앱 비밀번호를 막아 둘 수 있습니다.\n"
              "   그때는 [Google로 로그인]을 쓰거나, 학교 메일 설정 → 전달 및 POP/IMAP에서 IMAP 사용을 켜 주세요."},
    {"name": "네이버", "domains": ["naver.com"], "host": "imap.naver.com", "smtp": "smtp.naver.com",
     "web": "https://mail.naver.com", "app_pw": "https://nid.naver.com/user2/help/myInfoV2?m=viewSecurity",
     "steps": "① 네이버 메일 → 환경설정 → POP3/IMAP 설정 → 위쪽 'IMAP/SMTP 설정' 탭 (POP3 탭 아님)\n"
              "     → 'IMAP/SMTP 사용: 사용함' 선택 → 아래 [저장]\n"
              "② 2단계 인증을 쓰면: 네이버 내정보 → 보안설정 → 2단계 인증 관리 → 애플리케이션 비밀번호 생성\n"
              "     (종류 '기타'로 만든 12자리를 비밀번호 칸에 입력)"},
    {"name": "다음/한메일", "domains": ["daum.net", "hanmail.net"], "host": "imap.daum.net", "smtp": "smtp.daum.net",
     "web": "https://mail.daum.net", "app_pw": "",
     "steps": "다음 메일 → 환경설정 → IMAP/POP3에서 'IMAP 사용'을 켜세요."},
    {"name": "카카오메일", "domains": ["kakao.com"], "host": "imap.kakao.com", "smtp": "smtp.kakao.com",
     "web": "https://mail.kakao.com", "app_pw": "",
     "steps": "카카오메일 → 설정 → IMAP/SMTP 사용을 켜고, 안내되는 앱 비밀번호가 있으면 그것을 입력하세요."},
    {"name": "네이트", "domains": ["nate.com"], "host": "imap.nate.com", "smtp": "smtp.mail.nate.com",
     "web": "https://mail.nate.com", "app_pw": "",
     "steps": "네이트 메일 → 환경설정 → POP3/IMAP 설정에서 IMAP 사용을 켜세요."},
    {"name": "iCloud", "domains": ["icloud.com", "me.com", "mac.com"], "host": "imap.mail.me.com",
     "smtp": "smtp.mail.me.com", "smtp_port": 587, "web": "https://www.icloud.com/mail",
     "app_pw": "https://account.apple.com", "steps": "Apple 계정 → 로그인 및 보안 → 앱 암호에서 만든 암호를 입력하세요."},
    {"name": "Outlook/Hotmail", "domains": ["outlook.com", "hotmail.com", "live.com", "outlook.kr"], "type": "outlook",
     "web": "https://outlook.live.com", "app_pw": "",
     "steps": "Outlook은 비밀번호 방식이 막혀 있어 Microsoft 로그인만 됩니다. Azure 앱의 Client ID가 필요합니다."},
    {"name": "기타 (직접 입력)", "domains": [], "host": "", "smtp": "", "web": "", "app_pw": "",
     "steps": "학교·회사 메일 등: 메일 이름과 IMAP 서버 주소를 입력하세요. (전산실 안내 참고)"},
]
OTHER = len(PROVIDERS) - 1


def provider_of_email(addr):
    dom = addr.split("@")[-1].lower().strip() if "@" in addr else ""
    return next((i for i, p in enumerate(PROVIDERS) if dom in p["domains"]), None)


def provider_by_mx(domain):
    """학교·회사 도메인의 메일 서버(MX)를 인터넷으로 조회 -> Google Workspace / Microsoft 365 / 네이버웍스 판별"""
    import requests
    r = requests.get("https://dns.google/resolve", params={"name": domain, "type": "MX"}, timeout=6)
    mx = " ".join(a.get("data", "") for a in r.json().get("Answer", [])).lower()
    if "google.com" in mx or "googlemail.com" in mx:
        return next(i for i, p in enumerate(PROVIDERS) if p["name"] == "Gmail"), "Google Workspace (Gmail)"
    if "outlook.com" in mx or "microsoft" in mx:
        return next(i for i, p in enumerate(PROVIDERS) if p.get("type") == "outlook"), "Microsoft 365"
    return None, mx


ENGINE_CHOICES = [("ollama", "Ollama (내 PC 로컬, 무료)"), ("anthropic", "Claude API"), ("openai", "OpenAI API"),
                  ("gemini", "Gemini API"),
                  ("lmstudio", "LM Studio (로컬)"), ("none", "사용 안 함 (요약 없이 메일만)")]


def _dialog_base(dlg, title):
    dlg.setWindowTitle(title)
    dlg.setWindowIcon(app_icon())
    dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)  # 위젯이 '항상 위'여도 가려지지 않게
    dlg.setSizeGripEnabled(True)  # 오른쪽 아래를 끌어 크기 조절


# ---------------- 일정 ----------------
class EventDialog(QDialog):
    def __init__(self, ev=None, deletable=False):
        super().__init__(None)
        _dialog_base(self, "일정 수정" if deletable else "일정 추가")
        self.ev, self.deleted = dict(ev or {}), False
        self.title = QLineEdit(self.ev.get("title", ""))
        self.date = QDateEdit(calendarPopup=True, displayFormat="yyyy-MM-dd (ddd)")
        self.date.setDate(QDate.fromString(self.ev.get("date", ""), "yyyy-MM-dd")
                          if self.ev.get("date") else QDate.currentDate())
        self.allday = QCheckBox("종일")
        self.time = QTimeEdit(displayFormat="HH:mm")
        t = self.ev.get("time", "")
        self.allday.setChecked(not t)
        self.time.setTime(QTime.fromString(t, "HH:mm") if t else QTime(9, 0))
        self.time.setEnabled(bool(t))
        self.allday.toggled.connect(lambda on: self.time.setEnabled(not on))
        self.remind = QComboBox()
        for name, v in REMIND:
            self.remind.addItem(name, v)
        self.remind.setCurrentIndex(max(0, self.remind.findData(self.ev.get("remind", 60))))
        self.memo = QPlainTextEdit(self.ev.get("memo", ""))
        self.memo.setFixedHeight(90)

        when = QHBoxLayout()
        when.addWidget(self.date, 1)
        when.addWidget(self.time)
        when.addWidget(self.allday)
        form = QFormLayout()
        form.addRow("제목", self.title)
        form.addRow("날짜·시간", when)
        form.addRow("알림", self.remind)
        form.addRow("메모", self.memo)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        if deletable:
            b = bb.addButton("삭제", QDialogButtonBox.DestructiveRole)
            b.clicked.connect(lambda *_: self._delete())
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.setMinimumWidth(380)

    def _delete(self):
        self.deleted = True
        self.accept()

    def value(self):
        return dict(title=self.title.text().strip() or "(제목 없음)", date=self.date.date().toString("yyyy-MM-dd"),
                    time="" if self.allday.isChecked() else self.time.time().toString("HH:mm"),
                    remind=self.remind.currentData(), memo=self.memo.toPlainText().strip(),
                    source=self.ev.get("source", ""))


# ---------------- 메일 계정 ----------------
class AccountDialog(QDialog):
    """메일 계정 추가/수정/로그인: 메일 종류 · 메일 주소 · 비밀번호만 입력 (서버 등은 자동)
    login=True: 계정 오류를 눌렀을 때 뜨는 로그인 창"""
    def __init__(self, acct=None, names=(), login=False):
        super().__init__(None)
        a = self.acct = dict(acct or {})
        self.names = set(names)
        _dialog_base(self, f"로그인 — {a.get('label', '')}" if login and a else ("메일 계정 수정" if a else "메일 계정 추가"))
        self.setMinimumWidth(460)
        self.kind = QComboBox()
        self.kind.addItems([p["name"] for p in PROVIDERS])
        self.addr = QLineEdit(placeholderText="예) hong@gmail.com, hong@naver.com")
        self.pw = QLineEdit(echoMode=QLineEdit.Password, placeholderText="비밀번호")
        self.label = QLineEdit(placeholderText="예) 학교 메일")          # 기타만
        self.host = QLineEdit(placeholderText="예) imap.school.ac.kr")    # 기타만
        self.cid = QLineEdit()                                            # Outlook만
        self.google_btn = QPushButton("🔑 Google로 로그인 (평소 비밀번호로, 앱 비밀번호 필요 없음)")
        self.google_btn.clicked.connect(lambda *_: self._oauth("gmail"))
        self.ms_btn = QPushButton("🔑 Microsoft로 로그인")
        self.ms_btn.clicked.connect(lambda *_: self._oauth("outlook"))
        self.oauth_lbl = QLabel("", wordWrap=True)
        self.steps = QLabel(wordWrap=True)
        self.steps.setStyleSheet("background:#f3f6fb; color:#334; padding:8px; border-radius:4px;")
        self.btn_app = QPushButton("🔗 앱 비밀번호 만들기 (페이지 열기)")
        self.btn_app.clicked.connect(lambda *_: self._p()["app_pw"] and webbrowser.open(self._p()["app_pw"]))
        self.btn_test = QPushButton("연결 테스트")
        self.btn_test.clicked.connect(lambda *_: self._test())
        self.banner = QLabel("이 계정에 로그인하지 못했습니다. 메일 주소와 비밀번호를 다시 입력하고 저장하세요.", wordWrap=True)
        self.banner.setStyleSheet("background:#fff4e5; color:#8a4b00; padding:8px; border-radius:4px;")
        self.banner.setVisible(login)
        self.oauth_done = a.get("type") == "outlook" or (a.get("type") == "gmail" and credentials_path().exists())

        self.form = f = QFormLayout()
        f.addRow("메일 종류", self.kind)
        f.addRow("메일 이름", self.label)
        f.addRow("메일 주소 (아이디)", self.addr)
        f.addRow("비밀번호", self.pw)
        f.addRow("IMAP 서버", self.host)
        f.addRow("Client ID", self.cid)
        tools = QHBoxLayout()
        tools.addWidget(self.btn_app)
        tools.addWidget(self.btn_test)
        tools.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("저장")
        bb.button(QDialogButtonBox.Cancel).setText("취소")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.banner)
        lay.addLayout(f)
        lay.addWidget(self.google_btn)
        lay.addWidget(self.ms_btn)
        lay.addWidget(self.oauth_lbl)
        lay.addWidget(self.steps)
        lay.addLayout(tools)
        lay.addWidget(bb)

        # 기존 계정이면 값 채우기
        addr = a.get("email") or a.get("user") or ""
        idx = provider_of_email(addr)
        if a.get("type") == "outlook":
            idx = PROVIDERS.index(next(p for p in PROVIDERS if p.get("type") == "outlook"))
        elif a.get("type") == "imap" and idx is None:
            idx = next((i for i, p in enumerate(PROVIDERS) if p.get("host") and p["host"] == a.get("host")), OTHER)
        self.kind.setCurrentIndex(idx if idx is not None else 0)
        self.addr.setText(addr)
        self.label.setText(a.get("label", ""))
        self.host.setText(a.get("host", ""))
        self.cid.setText(a.get("client_id", ""))
        if a.get("type") == "imap":
            self.pw.setPlaceholderText("저장됨 (바꿀 때만 입력)")
        if a.get("type") in ("gmail", "outlook"):
            self.oauth_lbl.setText("✅ 브라우저 로그인 방식으로 연결된 계정입니다. 다시 로그인하려면 위 버튼을 누르세요.")
        self._update()
        self.kind.currentIndexChanged.connect(lambda *_: (setattr(self, "oauth_done", False), self._update()))
        self.addr.textEdited.connect(self._auto_kind)
        self.addr.editingFinished.connect(self._check_mx)
        (self.pw if addr else self.addr).setFocus()

    def _p(self):
        return PROVIDERS[self.kind.currentIndex()]

    def _auto_kind(self, text):
        """메일 주소를 입력하면 종류 자동 선택"""
        i = provider_of_email(text)
        if i is not None and i != self.kind.currentIndex():
            self.kind.setCurrentIndex(i)
        elif i is None and "@" in text and self.kind.currentIndex() != OTHER and "." in text.split("@")[-1]:
            self.kind.setCurrentIndex(OTHER)
        if self.kind.currentIndex() == OTHER and "@" in text and not self.host.isModified():
            self.host.setText("imap." + text.split("@")[-1])  # 추측값 (직접 고칠 수 있음)

    def _check_mx(self):
        """기타 도메인이면 실제 메일 서버 종류를 확인 (예: yonsei.ac.kr -> Google Workspace)"""
        text = self.addr.text().strip()
        if "@" not in text or provider_of_email(text) is not None:
            return
        dom = text.split("@")[-1].lower()
        if getattr(self, "_mx_dom", None) == dom:
            return
        self._mx_dom = dom

        def ok(res):
            i, what = res
            if i is not None and self.addr.text().strip().endswith("@" + dom):
                self.kind.setCurrentIndex(i)
                self.label.setText(dom)
                self.oauth_lbl.setVisible(True)
                self.oauth_lbl.setText(f"ℹ {dom} 은(는) {what} 메일입니다. 서버를 자동으로 맞췄습니다.")
        self._mx_job = Job(lambda: provider_by_mx(dom), ok, lambda e: None)

    def _update(self):
        p = self._p()
        other, outlook = self.kind.currentIndex() == OTHER, p.get("type") == "outlook"
        gmail_oauth = p["name"] == "Gmail" and credentials_path().exists()
        for w, show in ((self.label, other), (self.host, other), (self.cid, outlook), (self.pw, not outlook)):
            self.form.setRowVisible(w, show)
        self.google_btn.setVisible(gmail_oauth)
        self.ms_btn.setVisible(outlook)
        self.oauth_lbl.setVisible(gmail_oauth or outlook)
        self.btn_app.setVisible(bool(p["app_pw"]))
        self.btn_app.setText("🔗 앱 비밀번호 만들기 (페이지 열기)" if p["name"] == "Gmail" else "🔗 비밀번호 설정 페이지 열기")
        self.btn_test.setVisible(not outlook)
        steps = p["steps"]
        if gmail_oauth:
            steps = "가장 쉬운 방법: 위의 [Google로 로그인]을 누르고 브라우저에서 평소처럼 로그인하세요.\n\n또는 " + steps
        self.steps.setText(steps)

    # ----- 접속 정보 -----
    def _imap(self):
        p = self._p()
        host = self.host.text().strip() if self.kind.currentIndex() == OTHER else p["host"]
        smtp = (host.replace("imap.", "smtp.", 1) if host.startswith("imap.") else host) if not p.get("smtp") else p["smtp"]
        return host, smtp, p.get("smtp_port", 465)

    def _password(self):
        pw = self.pw.text().replace(" ", "") if self._p()["name"] == "Gmail" else self.pw.text()  # 앱 비밀번호의 띄어쓰기 제거
        if not pw:
            try:
                pw = get_keyring().get_password(KR_SERVICE, f"{self.addr.text().strip()}@{self._imap()[0]}") or ""
            except Exception:
                pw = ""
        return pw

    def _name(self, t):
        name = self.acct.get("name")
        if not name:
            name, n = t, 1
            while name in self.names:
                n += 1
                name = f"{t}{n}"
        return name

    def _test(self, quiet=False):
        """입력한 메일 주소·비밀번호로 실제 접속해 보기. 성공하면 True"""
        user, pw, (host, _, _) = self.addr.text().strip(), self._password(), self._imap()
        if not (user and host and pw):
            QMessageBox.warning(self, "연결 테스트", "메일 주소와 비밀번호를 입력하세요." if host else "IMAP 서버를 입력하세요.")
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            c = ImapClient(host=host, user=user, password=pw)
            c.open()
            n = len(c.unread(3, 100))
            c.close()
            QApplication.restoreOverrideCursor()
            if not quiet:
                QMessageBox.information(self, "연결 테스트", f"✅ 연결 성공!\n최근 3일 안 읽은 메일 {n}통\n\n'저장'을 누르면 적용됩니다.")
            return True
        except Exception as e:
            QApplication.restoreOverrideCursor()
            self._fail(e)
            return False

    def _fail(self, e):
        """로그인 실패 안내. 앱 비밀번호가 필요한 경우 만드는 방법과 페이지 바로가기"""
        p = self._p()
        box = QMessageBox(QMessageBox.Warning, "로그인 실패", f"❌ {friendly_error(e)}", parent=self)
        box.setInformativeText(p["steps"])
        box.setDetailedText(str(e))
        go = box.addButton("🔗 페이지 열기", QMessageBox.ActionRole) if p["app_pw"] else None
        box.addButton("확인", QMessageBox.AcceptRole)
        box.exec()
        if go is not None and box.clickedButton() is go:
            webbrowser.open(p["app_pw"])

    def _oauth(self, t):
        """Google/Microsoft 로그인을 지금 바로 진행 (브라우저가 열림)"""
        if t == "outlook" and not self.cid.text().strip():
            return QMessageBox.warning(self, "로그인", "Client ID를 먼저 입력하세요.")
        tok = data(f"token_{self._name(t)}.json")
        if tok.exists():
            tok.unlink()  # 새로 로그인

        def run():
            cl = (GmailClient(credentials_path(), tok, email=self.addr.text().strip()) if t == "gmail"
                  else OutlookClient(self.cid.text().strip(), tok))
            cl.open()
            return cl.address()

        def ok(addr):
            self.oauth_lbl.setText(f"✅ 로그인됨: {addr}  — '저장'을 누르면 적용됩니다.")
            self.addr.setText(addr)
            self.oauth_done = True

        self.oauth_lbl.setText("브라우저에서 로그인하고 '허용'을 눌러 주세요…")
        self._job = Job(run, ok, lambda e: self.oauth_lbl.setText(f"❌ {friendly_error(e)}"))

    def _ok(self):
        p, user = self._p(), self.addr.text().strip()
        if p.get("type") == "outlook" or (p["name"] == "Gmail" and self.oauth_done and not self.pw.text()):
            if not self.oauth_done:
                return QMessageBox.warning(self, "확인", "위의 로그인 버튼으로 먼저 로그인하세요.")
            return self.accept()
        if not user or "@" not in user:
            return QMessageBox.warning(self, "확인", "메일 주소를 전체로 입력하세요. (예: hong@naver.com)")
        if self.kind.currentIndex() == OTHER and not self.host.text().strip():
            return QMessageBox.warning(self, "확인", "IMAP 서버를 입력하세요.")
        if not self._password():
            return QMessageBox.warning(self, "확인", "비밀번호를 입력하세요.")
        if not self._test(quiet=True):  # 실패하면 안내만 하고 창은 그대로 (다시 입력)
            return
        try:
            get_keyring().set_password(KR_SERVICE, f"{user}@{self._imap()[0]}", self._password())
        except Exception as e:
            return QMessageBox.warning(self, "오류", f"비밀번호 저장 실패: {e}")
        self.accept()

    def value(self):
        p, user = self._p(), self.addr.text().strip()
        base = {"enabled": self.acct.get("enabled", True)}
        if p.get("type") == "outlook":
            return dict(base, name=self._name("outlook"), label="Outlook", type="outlook",
                        client_id=self.cid.text().strip(), email=user)
        if p["name"] == "Gmail" and self.oauth_done and not self.pw.text():
            return dict(base, name=self._name("gmail"), label="Gmail", type="gmail", email=user)
        host, smtp, sport = self._imap()
        dom = user.split("@")[-1].lower()
        if self.kind.currentIndex() == OTHER:
            label = self.label.text().strip() or dom
        elif dom not in p["domains"] or dom == "yonsei.ac.kr":  # 학교·회사 계정은 도메인으로 표시
            label = self.label.text().strip() if self.label.text().strip() not in ("", p["name"]) else dom
        else:
            label = p["name"]
        return dict(base, name=self._name("imap"), label=label, type="imap", host=host, port=993, user=user,
                    email=user, web_url=(f"https://mail.google.com/mail/u/{user}" if "gmail" in host else p["web"])
                    or f"https://{dom}", keyring=True,
                    smtp_host=smtp, smtp_port=sport)


# ---------------- AI 연결 도우미 ----------------
class _Prog(QObject):
    sig = Signal(int, str)


OLLAMA_SIZES = [("qwen3:4b", "가벼움 — 약 2.5GB, 빠름 (일반 PC)"), ("qwen3:8b", "기본 — 약 5GB, 더 정확 (그래픽카드 권장)")]


class AISetupDialog(QDialog):
    """메일 요약·번역에 쓸 AI 연결: ① Gemini 무료 키(설치 없음) ② 내 PC Ollama 모델 자동 받기"""
    def __init__(self, cfg, on_cfg, auto_pull=False):
        super().__init__(None)
        _dialog_base(self, "AI 연결 (메일 요약·번역)")
        self.cfg, self.on_cfg, self.jobs = cfg, on_cfg, []
        self.setMinimumWidth(520)
        intro = QLabel("메일 요약·번역에 쓸 AI를 연결합니다. <b>둘 중 편한 방법 하나만</b> 하면 됩니다.", wordWrap=True)

        g = QGroupBox("① Gemini — 설치 없음 · 무료 (추천)")
        gl = QVBoxLayout(g)
        gl.addWidget(QLabel("1) [무료 키 받기]를 눌러 Google 계정으로 로그인 → 'API 키 만들기(Create API key)'\n"
                            "2) 만들어진 키를 복사해서 아래에 붙여넣고 [연결하고 저장]\n"
                            "※ 각자 자기 Google 계정의 무료 사용량을 씁니다 (카드 등록 불필요).", wordWrap=True))
        b_key = QPushButton("🔗 무료 키 받기 (aistudio.google.com)")
        b_key.clicked.connect(lambda *_: webbrowser.open("https://aistudio.google.com/apikey"))
        self.key = QLineEdit(echoMode=QLineEdit.Password, placeholderText="AIza… 로 시작하는 키를 붙여넣기")
        self.b_gem = QPushButton("연결하고 저장")
        self.b_gem.clicked.connect(lambda *_: self._save_gemini())
        self.g_msg = QLabel("", wordWrap=True)
        row = QHBoxLayout()
        row.addWidget(self.key, 1)
        row.addWidget(self.b_gem)
        gl.addWidget(b_key)
        gl.addLayout(row)
        gl.addWidget(self.g_msg)

        o = QGroupBox("② 내 PC에서 (Ollama) — 인터넷 없이 · 메일이 밖으로 나가지 않음")
        ol = QVBoxLayout(o)
        self.o_status = QLabel("Ollama 확인 중…", wordWrap=True)
        self.size = QComboBox()
        for k, n in OLLAMA_SIZES:
            self.size.addItem(n, k)
        cur = cfg["engines"]["ollama"].get("model", "qwen3:8b")
        self.size.setCurrentIndex(max(0, self.size.findData(cur)))
        self.b_pull = QPushButton("⬇ AI 모델 자동 받기")
        self.b_pull.clicked.connect(lambda *_: self._pull())
        self.b_inst = QPushButton("🔗 Ollama 설치 페이지")
        self.b_inst.clicked.connect(lambda *_: webbrowser.open("https://ollama.com/download"))
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        row2 = QHBoxLayout()
        row2.addWidget(self.size, 1)
        row2.addWidget(self.b_pull)
        row2.addWidget(self.b_inst)
        ol.addWidget(self.o_status)
        ol.addLayout(row2)
        ol.addWidget(self.bar)

        close = QPushButton("닫기")
        close.clicked.connect(lambda *_: self.close())
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(g)
        lay.addWidget(o)
        lay.addWidget(close, 0, Qt.AlignRight)
        self.prog = _Prog()
        self.prog.sig.connect(self._progress, Qt.QueuedConnection)
        self._check(auto_pull)

    def _ollama(self):
        e = self.cfg["engines"]["ollama"]
        return OllamaEngine(self.size.currentData(), e.get("host", "http://localhost:11434"))

    def _check(self, auto_pull=False):
        eng = self._ollama()

        def run():
            err = eng.ensure_server()
            return err, ([] if err else eng._tags())

        def done(res):
            err, tags = res
            installed = _ollama_exe() is not None or not err
            self.b_inst.setVisible(not installed)
            self.b_pull.setEnabled(installed)
            self.size.setEnabled(installed)
            if not installed:
                self.o_status.setText("Ollama가 설치되어 있지 않습니다. 설치가 번거로우면 ① Gemini를 쓰세요.")
            elif err:
                self.o_status.setText(f"⚠ {err}")
            elif tags:
                have = ", ".join(tags)
                ok = self._ollama().has_model(tags)
                self.o_status.setText(f"✅ Ollama 실행 중 · 받은 모델: {have}"
                                      + ("" if ok else "\n선택한 모델이 없습니다. [⬇ AI 모델 자동 받기]를 누르세요."))
            else:
                self.o_status.setText("Ollama 실행 중 · 아직 받은 모델이 없습니다. 크기를 고르고 [⬇ AI 모델 자동 받기]를 누르세요.")
            if auto_pull and installed and not err and not self._ollama().has_model(tags):
                self._pull()
        self.jobs.append(Job(run, done, lambda e: self.o_status.setText(f"⚠ {friendly_error(e)}")))

    def _progress(self, pct, status):
        self.bar.setVisible(True)
        self.bar.setValue(pct)
        self.o_status.setText(f"⬇ 받는 중… {pct}%  ({status})  — 창을 닫아도 계속 받습니다")

    def _pull(self):
        model = self.size.currentData()
        self.b_pull.setEnabled(False)
        self.b_pull.setText("받는 중…")
        eng = self._ollama()

        def done(_):
            self.cfg["engines"]["ollama"]["model"] = model
            self.cfg["engine"] = "ollama"
            self.on_cfg()
            self.bar.setValue(100)
            self.b_pull.setText("✅ 완료")
            self.o_status.setText(f"✅ AI 모델({model}) 설치 완료! 이제 메일 요약·번역을 내 PC에서 합니다.")

        def fail(e):
            self.b_pull.setEnabled(True)
            self.b_pull.setText("⬇ AI 모델 자동 받기")
            self.o_status.setText(f"❌ 받기 실패: {friendly_error(e)}")
        self.jobs.append(Job(lambda: eng.pull(model, lambda p, s: self.prog.sig.emit(p, s)), done, fail))

    def _save_gemini(self):
        k = self.key.text().strip()
        if not k:
            return self.g_msg.setText("키를 붙여넣어 주세요.")
        try:
            get_keyring().set_password(KR_SERVICE, "engine:gemini", k)
        except Exception as e:
            return self.g_msg.setText(f"❌ 키 저장 실패: {e}")
        self.cfg["engines"].setdefault("gemini", {"type": "gemini", "model": "auto"})["keyring"] = True
        self.b_gem.setEnabled(False)
        self.g_msg.setText("연결 확인 중…")

        def run():
            eng = make_engine(self.cfg, "gemini")
            eng.chat("짧게 답한다.", "'연결됨'이라고만 답해")
            return eng.model

        def done(model):
            self.cfg["engine"] = "gemini"
            self.on_cfg()
            self.b_gem.setEnabled(True)
            self.g_msg.setText(f"✅ 연결됨 ({model}) — 이제 메일 요약·번역을 Gemini로 합니다.")

        def fail(e):
            self.b_gem.setEnabled(True)
            self.g_msg.setText(f"❌ 연결 실패: {friendly_error(e)}\n키를 다시 확인해 주세요.")
        self.jobs.append(Job(run, done, fail))


# ---------------- 설정 ----------------
class SettingsDialog(QDialog):
    """모양: 바꾸는 즉시 반영 / 계정·엔진: 저장 시 config.json에 기록 후 새로고침"""
    def __init__(self, s, defaults, on_change, cfg, on_cfg):
        super().__init__(None)
        _dialog_base(self, "위젯 설정")
        self.s, self.defaults, self.on, self.cfg, self.on_cfg = s, defaults, on_change, cfg, on_cfg
        self.setMinimumWidth(460)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._look_tab(), "모양")
        self.tabs.addTab(self._account_tab(), "메일 계정")
        self.tabs.addTab(self._engine_tab(), "요약 엔진")
        info = QLabel(f"v{VERSION} · 데이터 폴더: {DATA_DIR}")
        info.setStyleSheet("color:#888;")
        btn_dir, btn_close = QPushButton("데이터 폴더 열기"), QPushButton("닫기")
        btn_dir.clicked.connect(lambda *_: os.startfile(str(DATA_DIR)) if hasattr(os, "startfile") else None)
        btn_close.clicked.connect(lambda *_: self.close())
        bottom = QHBoxLayout()
        bottom.addWidget(info, 1)
        bottom.addWidget(btn_dir)
        bottom.addWidget(btn_close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addLayout(bottom)
        self.sync()

    # ----- 모양 -----
    def _look_tab(self):
        self.font_box = QFontComboBox()
        self.font_size = QSpinBox(minimum=7, maximum=28, suffix=" pt")
        self.ui_font = QSpinBox(minimum=7, maximum=24, suffix=" pt")
        self.ui_scale = QCheckBox("탭·제목 글자도 창 크기에 맞춰 자동으로 커지기")
        self.clock_size = QSlider(Qt.Horizontal, minimum=80, maximum=320)
        self.clock_lbl = QLabel()
        self.text_btn, self.bg_btn = QPushButton(), QPushButton()
        self.alpha = QSlider(Qt.Horizontal, minimum=0, maximum=100)
        self.alpha_lbl = QLabel()
        self.mode = QComboBox()
        self.mode.addItems(["아날로그", "디지털"])
        self.clock_lock = QCheckBox("시계 클릭으로 전환 안 함 (실수 방지)")
        self.pos_lock = QCheckBox("위치·크기 고정")
        self.auto_scale = QCheckBox("창 크기에 맞춰 달력·시계 크기 자동 조절")
        self.top = QCheckBox("항상 위에 표시")

        theme_row = QHBoxLayout()
        for key, name in (("dark", "🌙 다크"), ("light", "☀ 화이트")):
            b = QPushButton(name)
            b.clicked.connect(lambda *_, k=key: self._theme(k))
            theme_row.addWidget(b)
        theme_row.addStretch()
        form = QFormLayout()
        form.addRow("테마", theme_row)
        form.addRow("글꼴", self.font_box)
        form.addRow("내용 글자 크기", self.font_size)
        form.addRow("탭·제목 글자 크기", self.ui_font)
        form.addRow("", self.ui_scale)
        form.addRow("", self.auto_scale)
        form.addRow("시계 크기", self._row(self.clock_size, self.clock_lbl))
        form.addRow("시계 형식", self.mode)
        form.addRow("", self.clock_lock)
        form.addRow("글자 색", self.text_btn)
        form.addRow("배경 색", self.bg_btn)
        form.addRow("배경 투명도", self._row(self.alpha, self.alpha_lbl))
        form.addRow("", QLabel("0% = 완전 투명, 100% = 완전 불투명"))
        form.addRow("", self.pos_lock)
        form.addRow("", self.top)
        btn_reset = QPushButton("모양 기본값으로")
        form.addRow("", btn_reset)

        self.font_box.currentFontChanged.connect(lambda f: self._set("font_family", f.family()))
        self.font_size.valueChanged.connect(lambda v: self._set("font_size", v))
        self.ui_font.valueChanged.connect(lambda v: self._set("ui_font", v))
        self.ui_scale.toggled.connect(lambda on: self._set("ui_scale", on))
        self.clock_size.valueChanged.connect(lambda v: (self.clock_lbl.setText(f"{v}px"), self._set("clock_size", v)))
        self.mode.currentIndexChanged.connect(lambda i: self._set("clock_mode", ["analog", "digital"][i]))
        self.alpha.valueChanged.connect(lambda v: (self.alpha_lbl.setText(f"{v}%"), self._set("bg_alpha", v)))
        self.clock_lock.toggled.connect(lambda on: self._set("clock_locked", on))
        self.pos_lock.toggled.connect(lambda on: self._set("pos_locked", on))
        self.auto_scale.toggled.connect(lambda on: (self.clock_size.setEnabled(not on), self._set("auto_scale", on)))
        self.top.toggled.connect(lambda on: self._set("pinned", on))
        self.text_btn.clicked.connect(lambda *_: self._pick("text_color", self.text_btn))
        self.bg_btn.clicked.connect(lambda *_: self._pick("bg_color", self.bg_btn))
        btn_reset.clicked.connect(lambda *_: self._reset())
        w = QWidget()
        w.setLayout(form)
        return w

    @staticmethod
    def _row(w, lbl):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        lbl.setMinimumWidth(48)
        h.addWidget(w, 1)
        h.addWidget(lbl)
        return box

    @staticmethod
    def _paint_btn(btn, color):
        btn.setText(color)
        fg = "black" if QColor(color).lightness() > 128 else "white"
        btn.setStyleSheet(f"background:{color}; color:{fg}; border:1px solid #888; padding:4px;")

    def sync(self):
        """위젯 쪽에서 바뀐 값(시계, 핀, 우클릭 메뉴)을 설정창에 반영"""
        s = self.s
        ws = (self.font_box, self.font_size, self.clock_size, self.alpha, self.mode, self.top, self.clock_lock,
              self.pos_lock, self.auto_scale, self.ui_font, self.ui_scale)
        for w in ws:
            w.blockSignals(True)
        self.font_box.setCurrentFont(QFont(s["font_family"]))
        self.font_size.setValue(s["font_size"])
        self.ui_font.setValue(s.get("ui_font", 10))
        self.ui_scale.setChecked(s.get("ui_scale", True))
        self.clock_size.setValue(s["clock_size"])
        self.clock_lbl.setText(f"{s['clock_size']}px")
        self.alpha.setValue(s["bg_alpha"])
        self.alpha_lbl.setText(f"{s['bg_alpha']}%")
        self.mode.setCurrentIndex(0 if s["clock_mode"] == "analog" else 1)
        self.top.setChecked(s["pinned"])
        self.clock_lock.setChecked(s.get("clock_locked", False))
        self.pos_lock.setChecked(s.get("pos_locked", False))
        self.auto_scale.setChecked(s.get("auto_scale", True))
        self.clock_size.setEnabled(not s.get("auto_scale", True))
        for w in ws:
            w.blockSignals(False)
        self._paint_btn(self.text_btn, s["text_color"])
        self._paint_btn(self.bg_btn, s["bg_color"])

    def _set(self, k, v):
        self.s[k] = v
        self.on(k)

    def _pick(self, k, btn):
        c = QColorDialog.getColor(QColor(self.s[k]), self, "색 선택")
        if c.isValid():
            self._paint_btn(btn, c.name())
            self._set(k, c.name())

    def _theme(self, key):
        self.s.update(THEMES[key])
        self.sync()
        self.on("theme")

    def _reset(self):
        self.s.update(self.defaults)
        self.sync()
        self.on("all")

    # ----- 메일 계정 -----
    def _account_tab(self):
        self.acc_list = QListWidget()
        self.acc_list.itemChanged.connect(self._acc_checked)
        self.acc_list.itemDoubleClicked.connect(lambda *_: self._acc_edit())
        b_add, b_edit, b_del = QPushButton("＋ 추가"), QPushButton("수정"), QPushButton("삭제")
        b_add.clicked.connect(lambda *_: self._acc_add())
        b_edit.clicked.connect(lambda *_: self._acc_edit())
        b_del.clicked.connect(lambda *_: self._acc_del())
        row = QHBoxLayout()
        for b in (b_add, b_edit, b_del):
            row.addWidget(b)
        row.addStretch()
        note = QLabel("체크하면 계정 설정창이 열리고, 저장하면 그 계정을 사용합니다. 체크를 끄면 잠시 쉬게 됩니다.\n"
                      "더블클릭하거나 '수정'을 눌러도 설정을 바꿀 수 있습니다. 비밀번호는 Windows 자격 증명 관리자에 저장됩니다.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#666;")
        self.primary = QCheckBox("받은편지함 '기본' 메일만 (Gmail 소셜·프로모션·업데이트·포럼 제외)")
        self.primary.setChecked(self.cfg["mail"].get("primary_only", True))
        self.primary.toggled.connect(lambda on: (self.cfg["mail"].__setitem__("primary_only", on), self.on_cfg()))
        self.mark_read = QCheckBox("위젯에서 메일을 열면 메일함에서도 '읽음'으로 표시")
        self.mark_read.setChecked(self.cfg["mail"].get("mark_read", True))
        self.mark_read.toggled.connect(lambda on: (self.cfg["mail"].__setitem__("mark_read", on), self.on_cfg()))
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(self.acc_list)
        v.addLayout(row)
        v.addWidget(self.primary)
        v.addWidget(self.mark_read)
        v.addWidget(note)
        self._acc_load()
        return w

    def _acc_load(self):
        self.acc_list.blockSignals(True)
        self.acc_list.clear()
        for a in self.cfg["accounts"]:
            who = a.get("user") or a.get("email") or a["type"]
            it = QListWidgetItem(f"{a.get('label', a['name'])}   ({who})")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a.get("enabled", True) else Qt.Unchecked)
            it.setData(Qt.UserRole, a["name"])
            self.acc_list.addItem(it)
        self.acc_list.blockSignals(False)

    def _acc_find(self):
        it = self.acc_list.currentItem()
        return next((a for a in self.cfg["accounts"] if it and a["name"] == it.data(Qt.UserRole)), None)

    def _acc_checked(self, it):
        """체크하면 그 계정 설정창을 열고, 저장해야 켜짐. 취소하면 체크를 되돌림"""
        a = next((x for x in self.cfg["accounts"] if x["name"] == it.data(Qt.UserRole)), None)
        if a is None:
            return
        if it.checkState() == Qt.Checked:
            dlg = AccountDialog(a)
            if not dlg.exec():
                self.acc_list.blockSignals(True)
                it.setCheckState(Qt.Unchecked)
                self.acc_list.blockSignals(False)
                return
            new = dict(dlg.value(), enabled=True)
            self.cfg["accounts"][self.cfg["accounts"].index(a)] = new
            self._acc_load()
        else:
            a["enabled"] = False
        self.on_cfg()

    def _acc_add(self):
        dlg = AccountDialog(names=[a["name"] for a in self.cfg["accounts"]])
        if dlg.exec():
            self.cfg["accounts"].append(dlg.value())
            self._acc_load()
            self.on_cfg()

    def _acc_edit(self):
        a = self._acc_find()
        if a:
            dlg = AccountDialog(a)
            if dlg.exec():
                self.cfg["accounts"][self.cfg["accounts"].index(a)] = dlg.value()
                self._acc_load()
                self.on_cfg()

    def _acc_del(self):
        a = self._acc_find()
        if a and QMessageBox.question(self, "계정 삭제", f"'{a.get('label', a['name'])}' 계정을 삭제할까요?") \
                == QMessageBox.Yes:
            self.cfg["accounts"].remove(a)
            self._acc_load()
            self.on_cfg()

    # ----- 요약 엔진 -----
    def _engine_tab(self):
        self.eng = QComboBox()
        choices = list(ENGINE_CHOICES)
        if self.cfg["engine"] not in dict(choices):
            choices.append((self.cfg["engine"], f"{self.cfg['engine']} (직접 만든 엔진)"))
        for key, name in choices:
            self.eng.addItem(name, key)
        self.model, self.host = QLineEdit(), QLineEdit()
        self.key = QLineEdit(echoMode=QLineEdit.Password)
        self.ctx = QPlainTextEdit(self.cfg.get("user_context", ""))
        self.ctx.setPlaceholderText("예) 대학원 연구자. 지도교수·학회·저널 메일은 중요, 마감 있는 행정 메일은 긴급.")
        self.ctx.setFixedHeight(80)
        self.refresh = QSpinBox(minimum=1, maximum=240, suffix=" 분")
        self.refresh.setValue(int(self.cfg.get("refresh_minutes", 10)))
        self.eng_msg = QLabel(wordWrap=True)
        self.eng_form = f = QFormLayout()
        f.addRow("엔진", self.eng)
        f.addRow("모델", self.model)
        f.addRow("서버 주소", self.host)
        f.addRow("API 키", self.key)
        f.addRow("중요도 기준", self.ctx)
        f.addRow("새로고침 간격", self.refresh)
        self.auto_tr = QCheckBox("외국어(영어 등) 메일은 열 때 자동으로 한국어 번역")
        self.auto_tr.setChecked(self.cfg["mail"].get("auto_translate", True))
        self.auto_tr.toggled.connect(lambda on: (self.cfg["mail"].__setitem__("auto_translate", on), self.on_cfg()))
        f.addRow("", self.auto_tr)
        btn = QPushButton("저장하고 다시 분석")
        btn.clicked.connect(lambda *_: self._eng_apply())
        f.addRow("", btn)
        b_setup = QPushButton("🧠 AI 연결 도우미 (Gemini 무료 키 / Ollama 모델 자동 받기)")
        b_setup.clicked.connect(lambda *_: self._open_setup())
        f.addRow("", b_setup)
        f.addRow(self.eng_msg)
        self.eng.setCurrentIndex(max(0, self.eng.findData(self.cfg["engine"])))
        self._eng_fields()
        self.eng.currentIndexChanged.connect(lambda *_: self._eng_fields())
        w = QWidget()
        w.setLayout(f)
        return w

    def _open_setup(self):
        self._setup = AISetupDialog(self.cfg, lambda: (self.on_cfg(), self._eng_sync()))
        self._setup.show()

    def _eng_sync(self):
        self.eng.setCurrentIndex(max(0, self.eng.findData(self.cfg["engine"])))
        self._eng_fields()

    def _eng_fields(self):
        key = self.eng.currentData()
        e = self.cfg["engines"].get(key, {"type": "none"})
        t = e["type"]
        self.model.setText(e.get("model", ""))
        self.host.setText(e.get("host") or e.get("base_url", ""))
        need_key = key in ("anthropic", "openai", "gemini")
        has_key = False
        if need_key:
            try:
                has_key = bool(get_keyring().get_password(KR_SERVICE, f"engine:{key}"))
            except Exception:
                pass
        self.key.clear()
        self.key.setPlaceholderText("저장됨 (바꿀 때만 입력)" if has_key else "API 키 입력")
        self.eng_form.setRowVisible(self.model, t not in ("none", "custom"))
        self.eng_form.setRowVisible(self.host, t == "ollama" or key == "lmstudio")
        self.eng_form.setRowVisible(self.key, need_key)
        self.eng_msg.setText({
            "ollama": "Ollama를 설치하고 'ollama pull 모델명'으로 모델을 받아야 합니다. (12GB 이상 GPU 권장)",
            "anthropic": "console.anthropic.com에서 API 키를 발급받으세요. 사용량만큼 요금이 나옵니다.",
            "openai": "platform.openai.com에서 API 키를 발급받으세요. 사용량만큼 요금이 나옵니다.",
            "gemini": "aistudio.google.com에서 API 키를 발급받으세요. 무료 사용량이 있습니다.",
            "lmstudio": "LM Studio에서 모델을 불러오고 Local Server를 켜세요.",
            "none": "메일 목록만 보여주고 요약·중요도 분류는 하지 않습니다.",
        }.get(key, ""))

    def _eng_apply(self):
        key = self.eng.currentData()
        e = self.cfg["engines"].setdefault(key, {"type": "none"})
        if e["type"] not in ("none", "custom"):
            e["model"] = self.model.text().strip() or e.get("model", "")
        if e["type"] == "ollama":
            e["host"] = self.host.text().strip() or e.get("host", "")
        elif key == "lmstudio":
            e["base_url"] = self.host.text().strip() or e.get("base_url", "")
        if self.key.text().strip():
            try:
                get_keyring().set_password(KR_SERVICE, f"engine:{key}", self.key.text().strip())
                e["keyring"] = True
            except Exception as ex:
                return QMessageBox.warning(self, "오류", f"API 키 저장 실패: {ex}")
        self.cfg["engine"] = key
        self.cfg["user_context"] = self.ctx.toPlainText().strip()
        self.cfg["refresh_minutes"] = self.refresh.value()
        self.on_cfg()
        self._eng_fields()
        self.eng_msg.setText("저장했습니다. 새 엔진으로 메일을 다시 확인합니다. (이미 분석한 메일은 그대로)")
