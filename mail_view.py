"""메일 보기 창(실제 메일함처럼 HTML·사진·첨부) + 답장 쓰기 창
- 보기: 위젯에서 메일을 더블클릭하면 열림. 본문 사진(cid)과 외부 이미지까지 표시, 첨부파일 열기/저장
- 답장: 위젯에서 바로 보내기(Gmail API / SMTP / Outlook) 또는 기본 브라우저(Chrome 등)로 메일함 열기"""
import base64, mimetypes, os, re, tempfile, webbrowser
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout,
                               QWidget)

from engines import pick_translator
from mail_sources import friendly_error, make_client
from summarizer import is_foreign, translate
from ui_parts import Job, app_icon

try:  # 실제 브라우저 엔진으로 HTML 메일 표시 (없으면 기본 표시기로)
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    def _external(url):
        """링크를 Windows 기본 브라우저(Chrome·Edge 등)로. mailto: 는 기본 메일 프로그램으로"""
        if url.scheme() in ("http", "https", "mailto", "ftp"):
            QDesktopServices.openUrl(url)

    class _Catcher(QWebEnginePage):
        """'새 창으로 열기' 링크(target=_blank)를 받아서 기본 브라우저로 넘기는 임시 페이지"""
        def acceptNavigationRequest(self, url, nav_type, is_main):
            _external(url)
            self.deleteLater()
            return False

    class _Page(QWebEnginePage):
        def acceptNavigationRequest(self, url, nav_type, is_main):
            # 메일 본문(내 PC의 임시 파일)만 이 창에서 열고, 메일 속 링크는 전부 기본 브라우저로
            if url.isLocalFile() or url.scheme() in ("data", "about", "blob"):
                return True
            if is_main or nav_type == QWebEnginePage.NavigationTypeLinkClicked:
                _external(url)
                return False
            return True  # 메일 안에 끼워진 작은 영역(iframe)은 그대로

        def createWindow(self, wtype):  # 새 창으로 여는 링크
            return _Catcher(self.profile(), self)
    WEB = True
except Exception:
    WEB = False


def html_of(m):
    """본문 HTML: 메일 속 사진(cid:)을 데이터로 바꿔 끼움. 텍스트 메일은 줄바꿈 유지"""
    body = m.get("html")
    if body:
        for cid, (mime, data) in m.get("inline", {}).items():
            body = body.replace(f"cid:{cid}", f"data:{mime};base64,{base64.b64encode(data).decode()}")
    else:
        body = f"<pre style='white-space:pre-wrap;font-family:inherit;font-size:14px'>{escape(m.get('text') or '')}</pre>"
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<style>body{font-family:'Malgun Gothic',sans-serif;margin:16px;background:#fff;color:#222}"
            "img{max-width:100%;height:auto}</style></head><body>" + body + "</body></html>")


def _engine(cfg, key=None):
    """번역에 쓸 엔진: 고른 엔진 -> Gemini·Claude·OpenAI(키가 있으면) -> 요약 엔진"""
    return pick_translator(cfg, key)


def _job(owner, fn, ok, fail):
    owner._jobs = getattr(owner, "_jobs", [])
    owner._jobs.append(Job(fn, ok, fail))


class MailViewer(QWidget):
    """메일 보기 창 (하나만 열리고, 다른 메일을 누르면 같은 창에 새로 표시. 일반 창이라 Windows 창 분할도 됨)"""
    def __init__(self, on_read=None, on_star=None, on_event=None, cfg=None):
        super().__init__(None)
        self.acct = self.rec = self.m = None
        self.cfg, self.ai_key, self.seq = cfg or {}, None, 0
        self.on_read, self.on_star, self.on_event = on_read, on_star, on_event
        self.setWindowIcon(app_icon())
        self.resize(900, 760)
        self.subject = QLabel(wordWrap=True)
        self.meta = QLabel(wordWrap=True, textInteractionFlags=Qt.TextSelectableByMouse)
        self.btn_reply, self.btn_all = QPushButton("↩ 답장"), QPushButton("↩↩ 전체 답장")
        self.btn_star = QPushButton("☆ 중요 표시")
        self.btn_web, self.btn_event = QPushButton("🌐 브라우저에서 열기"), QPushButton("📅 일정에 추가")
        self.btn_tr = QPushButton("🔤 한국어로 번역")
        self.btn_tr.setEnabled(False)
        self.btn_tr.clicked.connect(lambda *_: self._translate())
        bar = QHBoxLayout()
        for b in (self.btn_reply, self.btn_all, self.btn_star, self.btn_tr, self.btn_event):
            bar.addWidget(b)
        bar.addStretch()
        bar.addWidget(self.btn_web)
        if WEB:
            self.view = QWebEngineView()
            self.view.setPage(_Page(self.view))
            st = self.view.settings()
            st.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)  # 외부 이미지 표시
            st.setAttribute(QWebEngineSettings.JavascriptEnabled, False)  # 메일 속 스크립트는 막음
        else:
            self.view = QTextBrowser(openExternalLinks=True)
        self.atts = QListWidget()
        self.atts.setMaximumHeight(90)
        self.atts.setVisible(False)
        self.atts.itemDoubleClicked.connect(self._open_att)
        self.att_lbl = QLabel("📎 첨부파일 (더블클릭: 열기)")
        self.att_lbl.setVisible(False)
        self.btn_save = QPushButton("💾 선택한 첨부파일 저장")
        self.btn_save.setVisible(False)
        self.btn_save.clicked.connect(lambda *_: self._save_att())

        lay = QVBoxLayout(self)
        lay.addWidget(self.subject)
        lay.addWidget(self.meta)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.att_lbl)
        lay.addWidget(self.atts)
        lay.addWidget(self.btn_save, 0, Qt.AlignLeft)
        self.btn_reply.clicked.connect(lambda *_: self._reply(False))
        self.btn_all.clicked.connect(lambda *_: self._reply(True))
        self.btn_star.clicked.connect(lambda *_: self._toggle_star())
        self.btn_web.clicked.connect(lambda *_: self.rec.get("url") and webbrowser.open(self.rec["url"]))
        self.btn_event.clicked.connect(lambda *_: self.on_event and self.on_event(self.rec))

    def load(self, acct, rec, mark_read=True, ai_key=None):
        """같은 창에 다른 메일 표시"""
        self.seq += 1
        seq = self.seq
        self.acct, self.rec, self.m, self.ai_key = acct, rec, None, ai_key
        self.translation = self._saved = None
        self.local_id = rec["id"].split(":", 1)[1]
        self.setWindowTitle(rec["subject"])
        self.subject.setText(f"<span style='font-size:16pt;font-weight:bold'>{escape(rec['subject'])}</span>")
        self.meta.setText(f"{escape(rec['sender'])}<br><span style='color:#777'>{escape(rec['date'])} · "
                          f"{escape(rec['account'])}</span>")
        self.atts.clear()
        for w in (self.atts, self.att_lbl, self.btn_save):
            w.setVisible(False)
        for b in (self.btn_reply, self.btn_all, self.btn_star, self.btn_tr):
            b.setEnabled(False)
        self.btn_tr.setText("🔤 한국어로 번역")
        self.btn_web.setEnabled(bool(rec.get("url")))
        self._set_html("<p style='color:#888'>메일을 불러오는 중…</p>")

        def run():
            cl = make_client(acct)
            cl.open(readonly=False)
            try:
                m = cl.fetch_full(self.local_id)
                if mark_read and rec.get("unread"):
                    cl.mark_read(self.local_id)
                return m
            finally:
                cl.close()

        def ok(m):
            if seq == self.seq:  # 그사이 다른 메일을 눌렀으면 무시
                self._loaded(m)

        def fail(e):
            if seq == self.seq:
                self._set_html(f"<h3>메일을 불러오지 못했습니다</h3><p>{escape(friendly_error(e))}</p>"
                               f"<p style='color:#999'>{escape(e)}</p>")
        _job(self, run, ok, fail)
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _set_html(self, h):
        if WEB:
            path = Path(tempfile.gettempdir()) / f"mailwidget_{os.getpid()}_{id(self)}.html"
            path.write_text(h, encoding="utf-8")  # setHtml은 2MB 제한이 있어서 파일로 띄움 (사진 많은 메일)
            self.view.setUrl(QUrl.fromLocalFile(str(path)))
        else:
            self.view.setHtml(h)

    def _loaded(self, m):
        self.m = m
        self._set_html(html_of(m))
        self.btn_tr.setEnabled(True)
        if is_foreign(m.get("text", "")) and self.cfg.get("mail", {}).get("auto_translate", True):
            self._translate(auto=True)  # 외국어 메일은 자동으로 한국어 번역
        to = f"<br><span style='color:#777'>받는 사람: {escape(m['to'])}</span>" if m.get("to") else ""
        cc = f"<br><span style='color:#777'>참조: {escape(m['cc'])}</span>" if m.get("cc") else ""
        self.meta.setText(f"{escape(m['sender'])}{to}{cc}<br><span style='color:#777'>{escape(m['date'])} · "
                          f"{escape(self.rec['account'])}</span>")
        if m.get("url"):
            self.rec["url"] = m["url"]
            self.btn_web.setEnabled(True)
        for b in (self.btn_reply, self.btn_all, self.btn_star):
            b.setEnabled(True)
        self._star_text(m.get("starred") or self.rec.get("marked"))
        if m["attachments"]:
            for a in m["attachments"]:
                self.atts.addItem(f"{a['name']}  ({len(a['data']) // 1024} KB)")
            for w in (self.atts, self.att_lbl, self.btn_save):
                w.setVisible(True)
        if self.rec.get("unread") and self.on_read:
            self.rec["unread"] = False
            self.on_read(self.rec)
        if getattr(self, "pending_reply", False):
            self.pending_reply = False
            self._reply(False)

    def _show(self):
        """번역이 있으면 원문 위에 한국어 번역을 붙여서 표시 (사진 있는 원문은 그대로 아래에)"""
        h = html_of(self.m)
        if self.translation:
            box = ("<div style='background:#eef4ff;border-left:4px solid #1a73e8;padding:12px 14px;margin-bottom:16px;"
                   "border-radius:6px;font-size:14px;line-height:1.6'><b>🔤 한국어 번역</b><br><br>"
                   + escape(self.translation).replace("\n", "<br>") + "</div><hr style='border:0;border-top:1px solid #ddd'>"
                   "<p style='color:#999;font-size:12px'>원문</p>")
            h = h.replace("<body>", "<body>" + box, 1)
        self._set_html(h)

    def _translate(self, auto=False):
        if self.translation is not None:  # 번역 보기/숨기기 전환
            self.translation, self._saved = None, self.translation
            self.btn_tr.setText("🔤 번역 다시 보기")
            return self._show()
        if getattr(self, "_saved", None):
            self.translation = self._saved
            self.btn_tr.setText("🔤 번역 숨기기")
            return self._show()
        self.btn_tr.setEnabled(False)
        self.btn_tr.setText("🔤 번역 중…")
        text = f"제목: {self.m['subject']}\n\n{self.m.get('text') or ''}"[:20000]

        seq = self.seq

        def ok(t):
            if seq != self.seq:
                return
            self.translation = t
            self.btn_tr.setEnabled(True)
            self.btn_tr.setText("🔤 번역 숨기기")
            self._show()

        def fail(e):
            self.btn_tr.setEnabled(True)
            self.btn_tr.setText("🔤 한국어로 번역")
            if auto:  # 자동 번역 실패는 조용히 (버튼 툴팁으로만 안내)
                self.btn_tr.setToolTip(f"자동 번역 실패: {friendly_error(e)}")
            else:
                QMessageBox.warning(self, "번역", friendly_error(e))
        _job(self, lambda: translate(_engine(self.cfg, self.ai_key), text, "ko"), ok, fail)

    def _star_text(self, on):
        self.starred = bool(on)
        self.btn_star.setText("★ 중요 해제" if on else "☆ 중요 표시")

    def _toggle_star(self):
        on = not self.starred
        self._star_text(on)
        if self.on_star:
            self.on_star(self.rec, on)

    def _att_path(self, i, folder=None):
        a = self.m["attachments"][i]
        folder = Path(folder or Path.home() / "Downloads")
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r'[\\/:*?"<>|]', "_", a["name"])
        p = folder / name
        p.write_bytes(a["data"])
        return p

    def _open_att(self, item):
        p = self._att_path(self.atts.row(item), tempfile.gettempdir())
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _save_att(self):
        i = self.atts.currentRow()
        if i < 0:
            return QMessageBox.information(self, "첨부파일", "저장할 첨부파일을 선택하세요.")
        folder = QFileDialog.getExistingDirectory(self, "저장할 폴더", str(Path.home() / "Downloads"))
        if folder:
            p = self._att_path(i, folder)
            QMessageBox.information(self, "첨부파일", f"저장했습니다:\n{p}")

    def _reply(self, reply_all):
        self._compose = ComposeDialog(self.acct, self.m, reply_all, self.rec.get("url", ""), cfg=self.cfg,
                                      ai_key=self.ai_key)
        self._compose.show()


class ComposeDialog(QDialog):
    """답장 쓰기: '보내기'를 누르면 실제로 발송됨. '브라우저에서 쓰기'는 기본 브라우저로 메일함을 염"""
    def __init__(self, acct, m, reply_all=False, url="", draft="", cfg=None, ai_key=None):
        super().__init__(None)
        self.acct, self.m, self.url, self.files, self.cfg, self.ai_key = acct, m, url, [], cfg or {}, ai_key
        self.setWindowTitle("답장 쓰기")
        self.setWindowIcon(app_icon())
        self.setSizeGripEnabled(True)
        self.resize(720, 620)
        self.from_lbl = QLabel("보내는 사람 확인 중…")
        to = m.get("reply_to") or m["sender"]
        cc = ""
        if reply_all:
            me = (acct.get("email") or acct.get("user") or "").lower()
            others = [f"{n} <{a}>" if n else a for n, a in getaddresses([m.get("to", ""), m.get("cc", "")])
                      if a and a.lower() != me and a.lower() != parseaddr(to)[1].lower()]
            cc = ", ".join(others)
        subj = m["subject"]
        self.to, self.cc = QLineEdit(to), QLineEdit(cc)
        self.subject = QLineEdit(subj if subj.lower().startswith(("re:", "답장:")) else f"Re: {subj}")
        quoted = "\n".join("> " + ln for ln in (m.get("text") or "").splitlines()[:200])
        self.marker = f"{m['date']}, {m['sender']} 작성:"
        self.body = QPlainTextEdit(f"{draft}\n\n\n{self.marker}\n{quoted}")
        self.att_lbl = QLabel("")
        form = QFormLayout()
        form.addRow("보내는 사람", self.from_lbl)
        form.addRow("받는 사람", self.to)
        form.addRow("참조", self.cc)
        form.addRow("제목", self.subject)
        b_att, b_web = QPushButton("📎 파일 첨부"), QPushButton("🌐 브라우저에서 쓰기")
        self.b_en = QPushButton("🔤 영어로 번역")
        self.b_en.setToolTip("내가 쓴 부분(인용문 위)을 영어로 바꿉니다")
        self.b_en.clicked.connect(lambda *_: self._to_english())
        self.b_send, b_cancel = QPushButton("📨 보내기"), QPushButton("취소")
        self.b_send.setDefault(True)
        row = QHBoxLayout()
        for b in (b_att, self.b_en, b_web):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(b_cancel)
        row.addWidget(self.b_send)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.body, 1)
        lay.addWidget(self.att_lbl)
        lay.addLayout(row)
        self.body.setFocus()
        self.body.moveCursor(QTextCursor.Start)
        b_att.clicked.connect(lambda *_: self._attach())
        b_web.clicked.connect(lambda *_: self.url and webbrowser.open(self.url))
        b_web.setEnabled(bool(url))
        b_cancel.clicked.connect(lambda *_: self.close())
        self.b_send.clicked.connect(lambda *_: self._send())

        def who():
            cl = make_client(self.acct)
            cl.open()
            try:
                return cl.address()
            finally:
                cl.close()
        _job(self, who, lambda a: (setattr(self, "addr", a), self.from_lbl.setText(a)),
             lambda e: self.from_lbl.setText(f"⚠ {friendly_error(e)}"))

    def _to_english(self):
        full = self.body.toPlainText()
        mine, sep, rest = full.partition(self.marker)
        if not mine.strip():
            return QMessageBox.information(self, "번역", "인용문 위에 답장 내용을 먼저 쓰세요.")
        self.b_en.setEnabled(False)
        self.b_en.setText("🔤 번역 중…")

        def ok(t):
            self.body.setPlainText(f"{t}\n\n\n{sep}{rest}" if sep else t)
            self.b_en.setEnabled(True)
            self.b_en.setText("🔤 영어로 번역")

        def fail(e):
            self.b_en.setEnabled(True)
            self.b_en.setText("🔤 영어로 번역")
            QMessageBox.warning(self, "번역", friendly_error(e))
        _job(self, lambda: translate(_engine(self.cfg, self.ai_key), mine.strip(), "en"), ok, fail)

    def _attach(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "첨부할 파일")
        self.files += paths
        self.att_lbl.setText("📎 " + ", ".join(Path(p).name for p in self.files) if self.files else "")

    def _build(self):
        msg = EmailMessage()
        msg["From"] = getattr(self, "addr", "") or self.acct.get("email") or self.acct.get("user", "")
        msg["To"] = self.to.text().strip()
        if self.cc.text().strip():
            msg["Cc"] = self.cc.text().strip()
        msg["Subject"] = self.subject.text().strip()
        if self.m.get("message_id"):  # 같은 대화로 묶이도록
            msg["In-Reply-To"] = self.m["message_id"]
            msg["References"] = f"{self.m.get('references', '')} {self.m['message_id']}".strip()
        msg.set_content(self.body.toPlainText())
        for p in self.files:
            ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
            main, sub = ctype.split("/", 1)
            msg.add_attachment(Path(p).read_bytes(), maintype=main, subtype=sub, filename=Path(p).name)
        return msg

    def _send(self):
        if not self.to.text().strip():
            return QMessageBox.warning(self, "보내기", "받는 사람을 입력하세요.")
        msg = self._build()
        self.b_send.setEnabled(False)
        self.b_send.setText("보내는 중…")
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def send():
            cl = make_client(self.acct)
            cl.open()
            try:
                cl.send(msg, self.m.get("thread", ""))
            finally:
                cl.close()

        def ok(_):
            QApplication.restoreOverrideCursor()
            QMessageBox.information(self, "보내기", "✅ 답장을 보냈습니다.")
            self.close()

        def fail(e):
            QApplication.restoreOverrideCursor()
            self.b_send.setEnabled(True)
            self.b_send.setText("📨 보내기")
            QMessageBox.warning(self, "보내기 실패", f"{friendly_error(e)}\n\n(원본 메시지: {e})")
        _job(self, send, ok, fail)
