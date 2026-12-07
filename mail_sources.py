"""메일 계정 모음. 모든 계정은 같은 인터페이스를 가짐:
목록  : open() / close() / unread(days, n) / recent(days, n) / get(id, max_chars) / contacts()
읽기  : fetch_full(id) -> 본문(HTML)·사진·첨부 / mark_read(id) / set_star(id, on)
보내기: address() / send(EmailMessage, thread)
- gmail   : Gmail API (OAuth)
- imap    : 네이버, 다음, 카카오, iCloud, Gmail(앱 비밀번호), 학교·회사 메일 (보내기는 SMTP)
- outlook : Outlook.com / Microsoft 365 (Microsoft Graph, OAuth)"""
import base64, datetime as dt, email, html, imaplib, json, os, re, smtplib
from email import policy
from email.utils import getaddresses, parsedate_to_datetime

import requests

from paths import KR_SERVICE, credentials_path, data, get_keyring

MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
PRIMARY_ONLY = True  # 받은편지함 '기본' 메일만 (Gmail 소셜·프로모션·업데이트·포럼, Outlook '기타' 제외). widget이 설정값으로 바꿈


def friendly_error(msg):
    """오류 메시지를 사람이 알아보기 쉬운 안내로"""
    m = str(msg).lower()
    if "credentials.json" in m:
        return "Google 로그인 설정 파일(credentials.json)이 없습니다. 메일 주소와 앱 비밀번호로 다시 로그인하세요."
    if any(x in m for x in ("application-specific password", "app password", "webalert", "web login required",
                            "please log in via your web browser")):
        return "이 계정은 실제 비밀번호로는 로그인할 수 없고 '앱 비밀번호'가 필요합니다. (2단계 인증 사용 계정)"
    if "check imap/smtp settings" in m:  # 네이버
        return ("네이버가 로그인을 거부했습니다. 네이버 메일 → 환경설정 → POP3/IMAP 설정의 'IMAP/SMTP 설정' 탭에서 "
                "'사용함' + 저장이 되었는지, 비밀번호(2단계 인증이면 애플리케이션 비밀번호)가 맞는지 확인하세요.")
    if any(x in m for x in ("authenticationfailed", "invalid credentials", "login fail", "authenticate",
                            "password", "username", "인증", "auth failed", "535")):
        return "아이디 또는 비밀번호(앱 비밀번호)가 맞지 않습니다."
    if any(x in m for x in ("insufficient", "scope", "403")):
        return "권한이 부족합니다. 다시 로그인해서 '읽기·보내기' 권한을 허용하세요."
    if any(x in m for x in ("invalid_grant", "token", "expired", "refresh")):
        return "로그인이 만료되었습니다. 다시 로그인하세요."
    if "imap" in m and any(x in m for x in ("disabled", "not enabled", "사용")):
        return "메일 설정에서 IMAP 사용이 꺼져 있습니다."
    if "11434" in m:
        return "요약 엔진(Ollama)이 실행되고 있지 않습니다."
    if any(x in m for x in ("timed out", "timeout", "getaddrinfo", "connection", "network", "unreachable", "11001")):
        return "메일 서버에 연결할 수 없습니다. 인터넷 연결이나 서버 주소를 확인하세요."
    return str(msg)


def _addrs(*values):
    return {a.lower() for _, a in getaddresses([v for v in values if v]) if "@" in a}


def _imap_utf7(s):
    """IMAP 폴더 이름(수정 UTF-7) -> 한글 (예: '&vPSwuNO4ycDVaA-' -> '보낸편지함')"""
    def dec(m):
        b = m.group(1)
        if not b:
            return "&"
        b = b.replace(",", "/") + "=" * (-len(b) % 4)
        return base64.b64decode(b).decode("utf-16-be", "ignore")
    return re.sub(r"&([^-]*)-", dec, s)


def _strip_html(t):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def _clean(t):
    return re.sub(r"\s+", " ", t or "").strip()


def _hdr(msg, k):
    try:
        return str(msg[k] or "")
    except Exception:
        return ""


def _part_text(part):
    try:
        return part.get_content()
    except Exception:
        raw = part.get_payload(decode=True) or b""
        try:
            return raw.decode(part.get_content_charset() or "utf-8", "ignore")
        except LookupError:
            return raw.decode("utf-8", "ignore")


def parse_message(raw):
    """원본 메일(bytes) -> 제목·보낸이·HTML 본문·본문 속 사진(cid)·첨부파일"""
    msg = email.message_from_bytes(raw, policy=policy.default)
    body_html = body_text = None
    inline, atts = {}, []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype, disp = part.get_content_type(), part.get_content_disposition()
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if ctype == "text/html" and disp != "attachment" and body_html is None:
            body_html = _part_text(part)
        elif ctype == "text/plain" and disp != "attachment" and body_text is None:
            body_text = _part_text(part)
        else:
            payload = part.get_payload(decode=True) or b""
            if cid and ctype.startswith("image/"):
                inline[cid] = (ctype, payload)
            if disp == "attachment" or (part.get_filename() and not cid):
                atts.append({"name": part.get_filename() or "첨부파일", "mime": ctype, "data": payload})
    return dict(subject=_hdr(msg, "subject") or "(제목 없음)", sender=_hdr(msg, "from"), to=_hdr(msg, "to"),
                cc=_hdr(msg, "cc"), date=_hdr(msg, "date"), message_id=_hdr(msg, "message-id"),
                references=_hdr(msg, "references"), reply_to=_hdr(msg, "reply-to"),
                html=body_html, text=body_text if body_text is not None else _clean(_strip_html(body_html or "")),
                inline=inline, attachments=atts, thread="")


# ---------------- Gmail ----------------
def _decode(d):
    return base64.urlsafe_b64decode(d.encode()).decode("utf-8", "ignore")


def _walk(p, mime):
    if p.get("mimeType") == mime and p.get("body", {}).get("data"):
        return _decode(p["body"]["data"])
    for c in p.get("parts", []) or []:
        t = _walk(c, mime)
        if t:
            return t
    return ""


def extract_body(payload):
    t = _walk(payload, "text/plain") or _strip_html(_walk(payload, "text/html"))
    return _clean(t)


class GmailClient:
    # 읽기 + 읽음/별표 표시(modify) + 답장 보내기(send). 예전(읽기 전용) 로그인은 자동으로 다시 로그인 요청
    SCOPES = ["https://www.googleapis.com/auth/gmail.modify", "https://www.googleapis.com/auth/gmail.send"]

    def __init__(self, cred_path, token_path, email="", **_):
        self.cred, self.token, self.email, self.svc = str(cred_path), str(token_path), email, None

    def open(self, readonly=True):
        if self.svc:
            return
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        creds = Credentials.from_authorized_user_file(self.token) if os.path.exists(self.token) else None
        if creds and not creds.has_scopes(self.SCOPES):
            creds = None  # 권한이 부족한 예전 로그인
        if creds and not creds.valid and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds or not creds.valid:  # 브라우저로 Google 로그인
            creds = InstalledAppFlow.from_client_secrets_file(self.cred, self.SCOPES).run_local_server(port=0)
        with open(self.token, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
        self.svc = build("gmail", "v1", credentials=creds, cache_discovery=False)

    def close(self):
        pass

    def list_ids(self, query, max_n):
        r = self.svc.users().messages().list(userId="me", q=query, maxResults=max_n).execute()
        return [m["id"] for m in r.get("messages", [])]

    def _q(self):
        return "in:inbox" + (" category:primary" if PRIMARY_ONLY else "")

    def unread(self, days, n):
        return self.list_ids(f"is:unread {self._q()} newer_than:{days}d", n)

    def recent(self, days, n):
        return self.list_ids(f"{self._q()} newer_than:{days}d", n)

    def mark_read_many(self, ids):
        for i in range(0, len(ids), 1000):
            self.svc.users().messages().batchModify(userId="me", body={"ids": ids[i:i + 1000],
                                                                       "removeLabelIds": ["UNREAD"]}).execute()

    def contacts(self, days=180, n=80):
        """내가 보낸 메일의 받는 사람들 = 주고받은 사람"""
        out = set()
        for i in self.list_ids(f"in:sent newer_than:{days}d", n):
            m = self.svc.users().messages().get(userId="me", id=i, format="metadata",
                                                metadataHeaders=["To", "Cc"]).execute()
            out |= _addrs(*(h["value"] for h in m["payload"].get("headers", [])))
        return out

    def _url(self, thread):
        return f"https://mail.google.com/mail/u/{self.email or 0}/#all/{thread}"

    def get(self, mid, max_chars=3000):
        m = self.svc.users().messages().get(userId="me", id=mid, format="full").execute()
        h = {x["name"].lower(): x["value"] for x in m["payload"].get("headers", [])}
        labels = m.get("labelIds", [])
        bulk = ("list-unsubscribe" in h or h.get("precedence", "").lower() in ("bulk", "list", "junk")
                or any(l in labels for l in ("CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS")))
        return dict(
            ts=int(m["internalDate"]), sender=h.get("from", ""), subject=h.get("subject", "(제목 없음)"), bulk=bulk,
            date=h.get("date", ""), starred="IMPORTANT" in labels, url=self._url(m["threadId"]),
            body=(extract_body(m["payload"]) or m.get("snippet", ""))[:max_chars],
        )

    def fetch_full(self, mid):
        m = self.svc.users().messages().get(userId="me", id=mid, format="raw").execute()
        d = parse_message(base64.urlsafe_b64decode(m["raw"].encode()))
        d.update(thread=m["threadId"], url=self._url(m["threadId"]), starred="STARRED" in m.get("labelIds", []))
        return d

    def mark_read(self, mid, read=True):
        body = {"removeLabelIds": ["UNREAD"]} if read else {"addLabelIds": ["UNREAD"]}
        self.svc.users().messages().modify(userId="me", id=mid, body=body).execute()

    def set_star(self, mid, on=True):
        body = {"addLabelIds": ["STARRED"]} if on else {"removeLabelIds": ["STARRED"]}
        self.svc.users().messages().modify(userId="me", id=mid, body=body).execute()

    def address(self):
        return self.email or self.svc.users().getProfile(userId="me").execute()["emailAddress"]

    def send(self, msg, thread=""):
        body = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
        if thread:
            body["threadId"] = thread
        self.svc.users().messages().send(userId="me", body=body).execute()


# ---------------- IMAP + SMTP ----------------
def _since(days):
    d = dt.date.today() - dt.timedelta(days=days)
    return f"{d.day:02d}-{MON[d.month - 1]}-{d.year}"  # locale 영향 없는 IMAP 날짜 형식


def imap_body(msg):
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    t = _part_text(part)
    return _clean(_strip_html(t) if part.get_content_subtype() == "html" else t)


class ImapClient:
    def __init__(self, host, user, password="", password_env="", keyring=False, port=993, folder="INBOX",
                 web_url="", smtp_host="", smtp_port=0, email="", **_):
        self.host, self.user, self.port, self.folder, self.web_url = host, user, port, folder, web_url
        self.password, self.password_env, self.keyring, self.c = password, password_env, keyring, None
        self.smtp_host = smtp_host or (host.replace("imap.", "smtp.", 1) if host.startswith("imap.") else host)
        self.smtp_port = int(smtp_port or (587 if "mail.me.com" in self.smtp_host else 465))
        self.email = email

    def _logins(self):
        """로그인 아이디 후보: 네이버·네이트는 '아이디'(@ 앞부분)를 먼저, 나머지는 메일 주소를 먼저"""
        u = self.user.strip()
        if "@" not in u:
            return [u]
        local = u.split("@")[0]
        return [local, u] if any(d in self.host for d in ("naver.com", "nate.com")) else [u, local]

    def _pw(self):
        if self.password:
            return self.password.strip()
        if self.password_env:
            return os.environ.get(self.password_env, "")
        if self.keyring:  # Windows 자격 증명 관리자에 저장된 비밀번호
            return (get_keyring().get_password(KR_SERVICE, f"{self.user}@{self.host}") or "").strip()
        return ""

    def open(self, readonly=True):
        pw, first = self._pw(), None
        for name in self._logins():  # 실패하면 서버가 연결을 끊으므로 시도할 때마다 새로 연결
            self.c = imaplib.IMAP4_SSL(self.host, self.port, timeout=30)
            try:
                self.c.login(name, pw)
                break
            except (imaplib.IMAP4.error, imaplib.IMAP4.abort, OSError) as e:
                first = first or e
                try:
                    self.c.shutdown()
                except Exception:
                    pass
                self.c = None
        else:
            raise first
        self.c.select(self.folder, readonly=readonly)  # 목록 가져올 때는 읽음 처리 안 되게 readonly

    def close(self):
        if self.c:
            try:
                self.c.logout()
            except Exception:
                pass
        self.c = None

    def _search(self, *crit, n):
        _, d = self.c.uid("SEARCH", None, *crit)
        return [u.decode() for u in d[0].split()][-n:][::-1]

    def _primary(self):
        """Gmail(앱 비밀번호)이면 Gmail 검색으로 '기본' 탭 메일만"""
        return ("X-GM-RAW", '"category:primary"') if PRIMARY_ONLY and "gmail" in self.host else ()

    def unread(self, days, n):
        return self._search(*self._primary(), "UNSEEN", "SINCE", _since(days), n=n)

    def recent(self, days, n):
        return self._search(*self._primary(), "SINCE", _since(days), n=n)

    def mark_read_many(self, ids):
        for i in range(0, len(ids), 200):
            self.c.uid("STORE", ",".join(ids[i:i + 200]), "+FLAGS", "(\\Seen)")

    def _sent_folder(self):
        _, rows = self.c.list()
        names = []
        for r in rows or []:
            line = r.decode("utf-8", "ignore") if isinstance(r, bytes) else str(r)
            m = re.match(r'\((.*?)\)\s+(?:"[^"]*"|NIL)\s+(.+)$', line)
            if not m:
                continue
            flags, name = m[1], m[2].strip().strip('"')
            if "\\Sent" in flags:  # 표준 '보낸편지함' 표시
                return name
            names.append(name)
        return next((n for n in names if any(x in _imap_utf7(n).lower() for x in ("sent", "보낸"))), None)

    def contacts(self, days=180, n=150):
        """보낸편지함의 받는 사람들 = 주고받은 사람"""
        folder, out = self._sent_folder(), set()
        if not folder:
            return out
        try:
            self.c.select(f'"{folder}"', readonly=True)
            uids = self._search("SINCE", _since(days), n=n)
            if uids:
                _, d = self.c.uid("FETCH", ",".join(uids), "(BODY.PEEK[HEADER.FIELDS (TO CC)])")
                for part in d:
                    if isinstance(part, tuple):
                        msg = email.message_from_bytes(part[1], policy=policy.default)
                        out |= _addrs(_hdr(msg, "to"), _hdr(msg, "cc"))
        finally:
            self.c.select(self.folder, readonly=True)
        return out

    def get(self, mid, max_chars=3000):
        _, d = self.c.uid("FETCH", mid, "(FLAGS BODY.PEEK[])")
        meta, raw = d[0]
        msg = email.message_from_bytes(raw, policy=policy.default)
        try:
            ts = int(parsedate_to_datetime(_hdr(msg, "date")).timestamp() * 1000)
        except Exception:
            ts = int(dt.datetime.now().timestamp() * 1000)
        bulk = bool(_hdr(msg, "list-unsubscribe")) or _hdr(msg, "precedence").lower() in ("bulk", "list", "junk")
        return dict(
            ts=ts, sender=_hdr(msg, "from"), subject=_hdr(msg, "subject") or "(제목 없음)", date=_hdr(msg, "date"),
            starred=b"\\Flagged" in meta, url=self.web_url, body=imap_body(msg)[:max_chars], bulk=bulk,
        )

    def fetch_full(self, mid):
        _, d = self.c.uid("FETCH", mid, "(FLAGS BODY.PEEK[])")
        meta, raw = d[0]
        out = parse_message(raw)
        out.update(url=self.web_url, starred=b"\\Flagged" in meta)
        return out

    def mark_read(self, mid, read=True):  # open(readonly=False) 상태에서
        self.c.uid("STORE", mid, "+FLAGS" if read else "-FLAGS", "(\\Seen)")

    def set_star(self, mid, on=True):
        self.c.uid("STORE", mid, "+FLAGS" if on else "-FLAGS", "(\\Flagged)")

    def address(self):
        if self.email:
            return self.email
        return self.user if "@" in self.user else f"{self.user}@{self.host.split('.', 1)[1]}"

    def send(self, msg, thread=""):
        first = None
        for name in self._logins():
            if self.smtp_port == 465:
                s = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=30)
            else:
                s = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30)
                s.starttls()
            try:
                s.login(name, self._pw())
            except smtplib.SMTPException as e:
                first = first or e
                try:
                    s.quit()
                except Exception:
                    pass
                continue
            try:
                s.send_message(msg)
            finally:
                s.quit()
            return
        raise first


# ---------------- Outlook (Microsoft Graph) ----------------
class OutlookClient:
    GRAPH = "https://graph.microsoft.com/v1.0/me"
    SCOPES = ["Mail.ReadWrite", "Mail.Send"]

    def __init__(self, client_id, token_path, tenant="common", **_):
        self.client_id, self.token, self.tenant, self.h = client_id, str(token_path), tenant, None

    def open(self, readonly=True):
        import msal
        cache = msal.SerializableTokenCache()
        if os.path.exists(self.token):
            cache.deserialize(open(self.token, encoding="utf-8").read())
        app = msal.PublicClientApplication(self.client_id, token_cache=cache,
                                           authority=f"https://login.microsoftonline.com/{self.tenant}")
        accts = app.get_accounts()
        r = app.acquire_token_silent(self.SCOPES, account=accts[0]) if accts else None
        if not r:  # 브라우저로 Microsoft 로그인
            r = app.acquire_token_interactive(self.SCOPES)
        if "access_token" not in r:
            raise RuntimeError(r.get("error_description", "Outlook 로그인 실패"))
        if cache.has_state_changed:
            open(self.token, "w", encoding="utf-8").write(cache.serialize())
        self.h = {"Authorization": f"Bearer {r['access_token']}", "Prefer": 'outlook.body-content-type="text"'}

    def close(self):
        pass

    def _req(self, method, path, **kw):
        r = requests.request(method, f"{self.GRAPH}{path}", headers={**self.h, **kw.pop("headers", {})},
                             timeout=30, **kw)
        r.raise_for_status()
        return r

    def _list(self, flt, n):
        r = self._req("GET", "/mailFolders/inbox/messages",
                      params={"$filter": flt, "$orderby": "receivedDateTime desc", "$top": n, "$select": "id"})
        return [m["id"] for m in r.json()["value"]]

    @staticmethod
    def _iso(days):
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _focused(self):
        return " and inferenceClassification eq 'focused'" if PRIMARY_ONLY else ""

    def unread(self, days, n):
        return self._list(f"receivedDateTime ge {self._iso(days)} and isRead eq false{self._focused()}", n)

    def mark_read_many(self, ids):
        for i in ids:
            self.mark_read(i)

    def recent(self, days, n):
        return self._list(f"receivedDateTime ge {self._iso(days)}{self._focused()}", n)

    def contacts(self, days=180, n=100):
        r = self._req("GET", "/mailFolders/sentitems/messages", params={"$top": n, "$select": "toRecipients,ccRecipients"})
        return {x["emailAddress"]["address"].lower() for m in r.json()["value"]
                for x in m.get("toRecipients", []) + m.get("ccRecipients", []) if x.get("emailAddress", {}).get("address")}

    def get(self, mid, max_chars=3000):
        m = self._req("GET", f"/messages/{mid}",
                      params={"$select": "subject,from,receivedDateTime,body,importance,webLink"}).json()
        a = (m.get("from") or {}).get("emailAddress", {})
        t = m["receivedDateTime"]
        return dict(
            ts=int(dt.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() * 1000),
            sender=f"{a.get('name', '')} <{a.get('address', '')}>", subject=m.get("subject") or "(제목 없음)",
            date=t, starred=m.get("importance") == "high", url=m.get("webLink", ""),
            body=_clean(m.get("body", {}).get("content", ""))[:max_chars],
        )

    def fetch_full(self, mid):
        d = parse_message(self._req("GET", f"/messages/{mid}/$value").content)
        m = self._req("GET", f"/messages/{mid}", params={"$select": "webLink,flag"}).json()
        d.update(url=m.get("webLink", ""), starred=m.get("flag", {}).get("flagStatus") == "flagged")
        return d

    def mark_read(self, mid, read=True):
        self._req("PATCH", f"/messages/{mid}", json={"isRead": read})

    def set_star(self, mid, on=True):
        self._req("PATCH", f"/messages/{mid}", json={"flag": {"flagStatus": "flagged" if on else "notFlagged"}})

    def address(self):
        me = self._req("GET", "", params={"$select": "mail,userPrincipalName"}).json()
        return me.get("mail") or me.get("userPrincipalName", "")

    def send(self, msg, thread=""):
        self._req("POST", "/sendMail", data=base64.b64encode(msg.as_bytes()), headers={"Content-Type": "text/plain"})


def make_client(a):
    """계정 설정(dict) 하나 -> 클라이언트"""
    c = dict(a)
    name, t = c.pop("name"), c.pop("type")
    if t == "gmail":
        return GmailClient(credentials_path(), data(f"token_{name}.json"), **c)
    if t == "imap":
        return ImapClient(**c)
    if t == "outlook":
        return OutlookClient(token_path=data(f"token_{name}.json"), **c)
    raise ValueError(f"알 수 없는 계정 type: {t}")


def make_clients(accounts):
    """config의 accounts 중 enabled인 것만 {name: client}로 생성"""
    return {a["name"]: make_client(a) for a in accounts if a.get("enabled", True)}
