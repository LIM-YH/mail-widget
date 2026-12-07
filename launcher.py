"""실행 진입점 (MailWidget.exe가 처음 실행하는 파일)
- 받아 둔 업데이트(%APPDATA%\\MailWidget\\update\\<버전>)가 있으면 그 코드로 실행
- 새 버전이 두 번 연속 제대로 켜지지 않거나 불러오다 오류가 나면 원래 버전으로 되돌림"""
import importlib.abc, importlib.util, json, os, shutil, subprocess, sys, time
from pathlib import Path

UPD = Path(os.environ.get("APPDATA", str(Path.home()))) / "MailWidget" / "update"
STATE = UPD / "state.json"


class _Finder(importlib.abc.MetaPathFinder):
    """업데이트 폴더에 같은 이름의 .py가 있으면 설치본 대신 그 파일을 불러옴"""
    def __init__(self, d):
        self.d = d

    def find_spec(self, name, path=None, target=None):
        f = self.d / f"{name}.py"
        return importlib.util.spec_from_file_location(name, f) if "." not in name and f.exists() else None


def _state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def _rollback(st, why):
    shutil.rmtree(UPD / st["ver"], ignore_errors=True)
    _write({"bad": st["ver"], "why": why})  # 같은 버전은 다시 받지 않음


def run():
    if "--restart" in sys.argv:  # 업데이트 적용 재시작: 이전 창이 완전히 닫힐 때까지 잠깐 기다림
        time.sleep(1.5)
    st = _state()
    if getattr(sys, "frozen", False) and st.get("ver") and (UPD / st["ver"]).exists():
        if not st.get("ok") and st.get("tries", 0) >= 2:
            _rollback(st, "두 번 연속 시작 실패")
        else:
            if not st.get("ok"):
                st["tries"] = st.get("tries", 0) + 1
                _write(st)
            sys.meta_path.insert(0, _Finder(UPD / st["ver"]))
            try:
                import widget
            except Exception as e:  # 새 코드가 설치본과 안 맞음 -> 되돌리고 원래 버전으로 다시 실행
                _rollback(st, repr(e))
                subprocess.Popen([sys.executable])
                return
            widget.main()
            return
    import widget
    widget.main()


if __name__ == "__main__":
    run()
