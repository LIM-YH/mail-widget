import hashlib, json, re
from datetime import date
from pathlib import Path

PRIO_ORDER = {"urgent": 0, "important": 1, "normal": 2, "low": 3}


def is_foreign(text):
    """한글이 거의 없고 영문 등이 많으면 외국어 메일"""
    t = text or ""
    ko = len(re.findall(r"[가-힣]", t))
    latin = len(re.findall(r"[A-Za-z]", t))
    return latin > 40 and ko < latin * 0.05


SYS_TR = {"ko": ("너는 전문 번역가다. 주어진 이메일 내용을 자연스러운 한국어로 번역한다. "
                 "사람 이름·회사명·주소·숫자·날짜·링크·코드는 그대로 두고, 문단 구분을 유지한다. 번역문만 출력한다."),
          "en": ("You are a professional translator. Translate the given Korean email text into natural, polite "
                 "business English. Keep names, numbers, dates and links. Keep paragraph breaks. Output only the translation.")}


def translate(engine, text, to="ko", chunk=3500):
    """긴 메일은 문단 단위로 나눠서 번역"""
    paras, parts, cur = (text or "").split("\n"), [], ""
    for p in paras:
        if len(cur) + len(p) > chunk and cur:
            parts.append(cur)
            cur = ""
        cur += p + "\n"
    if cur.strip():
        parts.append(cur)
    out = [re.sub(r"(?s)<think>.*?</think>", "", engine.chat(SYS_TR[to], c)).strip() for c in parts]
    return "\n\n".join(out)

MAIL_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "priority": {"type": "string", "enum": list(PRIO_ORDER)},
        "category": {"type": "string"},
        "action": {"type": "string"},
        "deadline": {"type": "string"},
        "deadline_date": {"type": "string"},
    },
    "required": ["summary", "priority", "category", "action", "deadline", "deadline_date"],
}

BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "requests": {"type": "array", "items": {"type": "object", "properties": {
            "n": {"type": "integer"}, "who": {"type": "string"}, "what": {"type": "string"},
            "deadline": {"type": "string"}}, "required": ["n", "who", "what", "deadline"]}},
    },
    "required": ["headline", "requests"],
}

NOISE = {"광고", "쇼핑", "뉴스레터", "뉴스", "SNS", "홍보", "프로모션"}  # 요약·안 읽음에서 빼는 종류
AD_RE = re.compile(r"^\s*[(\[【]\s*(광고|AD|홍보)\s*[)\]】]", re.I)  # 정보통신망법상 광고 메일 제목 표시


def is_noise(r):
    """광고·뉴스레터·SNS 등 '쓸데없는' 메일인지"""
    return r.get("priority") == "low" or r.get("category") in NOISE or bool(AD_RE.match(r.get("subject", "")))


SYS_MAIL = """너는 이메일 비서다. 메일 하나를 읽고 JSON으로만 답한다.
- summary: 2줄 (줄바꿈으로 구분, 각 줄 45자 이내, 인사말·서명 제외, 제목을 그대로 되풀이하지 말 것)
    1줄: 무슨 메일인지 (메일의 목적. 예: "포닥 지원 서류 보완 요청", "학회 발표 일정 확정 안내")
    2줄: 핵심 내용 (날짜·금액·조건·결정 사항 등 구체적으로)
  메일이 영어 등 외국어여도 summary·action·deadline은 반드시 한국어로 쓴다
- priority: urgent(오늘·내일 마감, 즉시 회신/조치 필요) / important(답장·조치가 필요하거나 중요한 발신자) /
            normal(참고용) / low(광고·뉴스레터·홍보·SNS·마케팅·자동 발송 알림)
  (내가 메일을 주고받은 적 있는 사람이 직접 보낸 메일은 한 단계 높게 판단)
- category: 업무, 연구, 행정, 금융, 개인, 알림, 광고, 뉴스레터, 쇼핑, SNS, 기타 중 하나
  (구독 해지 링크가 있는 대량 발송 메일은 대부분 광고·뉴스레터. 단, 논문 심사·학회·은행 거래처럼 나에게 필요한 알림은 '알림')
- action: 내가 해야 할 일 (없으면 "")
- deadline: 기한 (없으면 "")
- deadline_date: 기한을 YYYY-MM-DD 형식으로 (오늘은 {today}. 기한이 없거나 날짜를 알 수 없으면 "")
받는 사람 정보: {ctx}"""

SYS_BRIEF = """너는 이메일 비서다. 번호가 붙은 오늘 메일 목록을 보고 브리핑을 한국어 JSON으로 작성한다.
광고·뉴스레터·홍보·자동 알림은 무시한다.
- headline: 오늘 상황 한 문장 (예: "답장이 필요한 메일 2통, 마감 1건")
- requests: 사람이 나에게 요청·질문·확인·제출을 부탁한 것만, 급한 순서.
    n=메일 번호, who=보낸 사람 이름, what=요청 내용 한 줄(30자 이내), deadline=기한(없으면 "")
    요청이 없으면 빈 배열
받는 사람 정보: {ctx}"""


def _name(sender):
    return re.sub(r"<.*?>", "", sender or "").strip().strip('"') or sender


class Summarizer:
    """engine이 None이면 요약 없이 본문 앞부분만 보여줌 (캐시하지 않음 -> 나중에 엔진을 켜면 분석됨)"""
    def __init__(self, engine, cache_path, user_context=""):
        self.engine, self.path, self.ctx = engine, Path(cache_path), user_context
        self.cache = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.cache.pop("mails", None)  # 예전 형식 요약은 버리고 새 형식으로 다시 분석
        self.cache.setdefault("m2", {})
        self.cache.setdefault("briefs", {})

    def cached(self, mid):
        return self.cache["m2"].get(mid)

    def analyze(self, mail):
        if hit := self.cached(mail["id"]):
            return hit
        rec = {k: mail.get(k, "") for k in ("id", "account", "url", "ts", "sender", "subject", "date")}
        rec["foreign"] = is_foreign(mail.get("subject", "") + " " + mail["body"])
        plain = dict(summary=mail["body"][:80], priority="normal", category="기타", action="", deadline="",
                     deadline_date="")
        if AD_RE.match(mail.get("subject", "")):  # '(광고)' 메일은 AI 없이 바로 제외 (빠름)
            rec.update(plain, summary="", priority="low", category="광고")
            self.cache["m2"][mail["id"]] = rec
            return rec
        if self.engine is None:
            return dict(rec, **plain)
        user = (f"계정: {mail.get('account', '')}\n보낸이: {mail['sender']}\n제목: {mail['subject']}\n날짜: {mail['date']}\n"
                f"메일함 중요 표시: {'예' if mail.get('starred') else '아니오'}\n"
                f"대량 발송(구독 해지 링크 있음): {'예' if mail.get('bulk') else '아니오'}\n"
                f"주고받은 적 있는 사람: {'예' if mail.get('contact') else '아니오'}\n\n{mail['body']}")
        try:
            ai = self.engine.json(SYS_MAIL.format(ctx=self.ctx, today=date.today().isoformat()), user, MAIL_SCHEMA)
            if ai.get("priority") not in PRIO_ORDER:
                ai["priority"] = "normal"
            rec.update({k: str(ai.get(k, "")).strip() for k in MAIL_SCHEMA["required"]})
            self.cache["m2"][mail["id"]] = rec
        except Exception as e:  # 엔진 실패 시 캐시하지 않고 다음 새로고침에 재시도
            rec.update(plain, error=str(e))
        return rec

    def brief(self, recs):
        """광고·뉴스레터 등은 빼고, 나에게 온 요청 위주. requests의 id로 메일을 바로 열 수 있음"""
        recs = [r for r in recs if not is_noise(r)]
        if not recs:
            return {"headline": "오늘 확인할 메일이 없습니다. (광고·뉴스 제외)", "requests": []}
        if self.engine is None:
            return {"headline": f"오늘 받은 메일 {len(recs)}통 (AI 미연결 — 우클릭 → 🧠 AI 연결)",
                    "requests": [{"id": r["id"], "who": _name(r["sender"]), "what": r["action"],
                                  "deadline": r["deadline"]} for r in recs if r.get("action")]}
        key = "b3:" + hashlib.md5(",".join(sorted(r["id"] for r in recs)).encode()).hexdigest()
        if key in self.cache["briefs"]:
            return self.cache["briefs"][key]
        lines = [f"{i}. [{r.get('account', '')}] {r['subject']} | 보낸이: {_name(r['sender'])} | "
                 f"{r['summary'].replace(chr(10), ' / ')}"
                 + (f" | 할 일: {r['action']}" if r["action"] else "")
                 + (f" | 기한: {r['deadline']}" if r["deadline"] else "") for i, r in enumerate(recs, 1)]
        try:
            b = self.engine.json(SYS_BRIEF.format(ctx=self.ctx), "\n".join(lines), BRIEF_SCHEMA)
            for q in b.get("requests", []):  # 번호 -> 메일 id (누르면 그 메일이 열리도록)
                n = q.get("n")
                q["id"] = recs[n - 1]["id"] if isinstance(n, int) and 1 <= n <= len(recs) else ""
            self.cache["briefs"] = dict(list(self.cache["briefs"].items())[-19:] + [(key, b)])
            return b
        except Exception as e:
            return {"headline": f"브리핑 생성 실패: {e}", "requests": []}

    def save(self, keep=600):
        m = sorted(self.cache["m2"].items(), key=lambda kv: kv[1]["ts"])[-keep:]
        self.cache["m2"] = dict(m)
        self.path.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
