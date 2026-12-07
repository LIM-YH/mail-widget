"""자동 업데이트
GitHub Releases의 latest.json 확인 -> 코드만 바뀐 경우 작은 update_<버전>.zip을 받아 두고 다음 실행부터 적용
(라이브러리가 바뀐 경우(base 증가)는 새 설치 파일이 필요하다고 알려 줌)"""
import hashlib, io, json, re, shutil, zipfile

import requests

from paths import APP_DIR, DATA_DIR, FROZEN, VERSION

REPO = "LIM-YH/mail-widget"
LATEST = f"https://github.com/{REPO}/releases/latest/download/latest.json"
PAGE = "https://lim-yh.github.io/mail-widget/"
UPD = DATA_DIR / "update"
STATE = UPD / "state.json"


def vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v)))


def base_version():
    """설치본에 들어 있는 라이브러리 세대 번호 (build.py가 base_version.txt로 넣음)"""
    try:
        return int((APP_DIR / "base_version.txt").read_text().strip())
    except Exception:
        return 0


def state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(st):
    UPD.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def mark_ok():
    """새 버전으로 정상 실행됨 -> 되돌리기 대상에서 뺌"""
    st = state()
    if st.get("ver") == VERSION and not st.get("ok"):
        st["ok"] = True
        _write(st)


def check():
    """None: 최신 / ("ready", info): 받아 둠, 재시작하면 적용 / ("installer", info): 새 설치 파일 필요"""
    if not FROZEN:
        return None
    info = requests.get(LATEST, timeout=15).json()
    ver = info["version"]
    if vt(ver) <= vt(VERSION) or ver == state().get("bad"):
        return None
    if base_version() < int(info.get("base", 0)):
        return ("installer", info)
    d = UPD / ver
    if not d.exists():
        raw = requests.get(info["zip"], timeout=120).content
        if hashlib.sha256(raw).hexdigest() != info["sha256"]:
            raise ValueError("업데이트 파일이 손상되었습니다")
        tmp = UPD / f"{ver}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        zipfile.ZipFile(io.BytesIO(raw)).extractall(tmp)
        tmp.rename(d)
    for p in UPD.iterdir():  # 지난 업데이트 폴더 정리 (지금 실행 중인 버전은 남김)
        if p.is_dir() and p.name not in (ver, VERSION):
            shutil.rmtree(p, ignore_errors=True)
    _write({"ver": ver, "ok": False, "tries": 0})
    return ("ready", info)
