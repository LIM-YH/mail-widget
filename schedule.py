"""일정 저장소 (schedule.json). 일정 하나:
{id, date:'YYYY-MM-DD', time:'HH:MM' 또는 ''(종일), title, memo, remind(분, -1=알림 없음), notified, source}"""
import json, re, uuid
from datetime import date, datetime, timedelta
from pathlib import Path


def guess_date(text, today=None):
    """'2026-12-10', '2026년 12월 10일', '12/10', '12.10', '12월 10일' -> 'YYYY-MM-DD' (못 찾으면 '')"""
    today, text = today or date.today(), text or ""
    try:
        m = re.search(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", text)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.search(r"(\d{1,2})\s*[/.월]\s*(\d{1,2})", text)
        if m:
            d = date(today.year, int(m[1]), int(m[2]))
            if d < today - timedelta(days=180):  # 12월에 받은 '1/5'는 내년
                d = d.replace(year=today.year + 1)
            return d.isoformat()
    except ValueError:
        pass
    return ""


class ScheduleStore:
    def __init__(self, path):
        self.path = Path(path)
        self.events = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []

    def save(self):
        self.path.write_text(json.dumps(self.events, ensure_ascii=False, indent=1), encoding="utf-8")

    @staticmethod
    def _key(e):
        return e["date"], e["time"] or "00:00"

    def add(self, ev):
        ev = dict(ev, id=uuid.uuid4().hex, notified=False)
        self.events.append(ev)
        self.save()
        return ev

    def get(self, eid):
        return next((e for e in self.events if e["id"] == eid), None)

    def update(self, eid, ev):
        for i, e in enumerate(self.events):
            if e["id"] == eid:
                self.events[i] = dict(ev, id=eid, notified=False)
        self.save()

    def delete(self, eid):
        self.events = [e for e in self.events if e["id"] != eid]
        self.save()

    def on(self, day):
        return sorted((e for e in self.events if e["date"] == day), key=self._key)

    def upcoming(self, days=60, today=None):
        t = today or date.today()
        a, b = t.isoformat(), (t + timedelta(days=days)).isoformat()
        return sorted((e for e in self.events if a <= e["date"] <= b), key=self._key)

    def days_in(self, year, month):
        pre = f"{year:04d}-{month:02d}-"
        return {int(e["date"][8:]) for e in self.events if e["date"].startswith(pre)}

    def due(self, now=None):
        """알림 시각이 된 일정 (한 번만). 종일 일정은 09:00 기준"""
        now, out = now or datetime.now(), []
        for e in self.events:
            if e.get("remind", -1) < 0 or e.get("notified"):
                continue
            start = datetime.fromisoformat(f"{e['date']}T{e['time'] or '09:00'}")
            if start - timedelta(minutes=e["remind"]) <= now <= start + timedelta(hours=1):
                e["notified"] = True
                out.append(e)
        if out:
            self.save()
        return out
