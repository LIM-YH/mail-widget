"""경로·설정 관리
- 개발 실행(python widget.py): 이 폴더에 모든 데이터 저장 (지금처럼)
- 설치본 실행(MailWidget.exe): 프로그램은 설치 폴더, 데이터는 %APPDATA%\\MailWidget 에 저장"""
import json, os, sys
from pathlib import Path

VERSION = "2.3.0"
KR_SERVICE = "mail-widget"  # Windows 자격 증명 관리자에 저장되는 이름
FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "MailWidget" if FROZEN else APP_DIR
DATA_DIR.mkdir(parents=True, exist_ok=True)
USER_CFG = DATA_DIR / "config.json"
CODE_DIR = Path(__file__).resolve().parent  # 자동 업데이트로 받은 코드면 update\<버전> 폴더


def data(name):
    return DATA_DIR / name


def credentials_path():
    p = DATA_DIR / "credentials.json"
    return p if p.exists() else APP_DIR / "credentials.json"


def _merge(base, over, depth=2):
    for k, v in over.items():
        if depth > 0 and isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v, depth - 1)
        else:
            base[k] = v
    return base


PLACEHOLDERS = {"네이버아이디", "다음아이디", "아이디", "IMAP 서버 주소", "Azure 앱 client_id"}


def load_config():
    """기본 설정(config.default.json) 위에 사용자 설정(config.json)을 덮어씀 -> 업데이트 때 새 항목 자동 추가"""
    src = CODE_DIR / "config.default.json"
    cfg = json.loads((src if src.exists() else APP_DIR / "config.default.json").read_text(encoding="utf-8"))
    if USER_CFG.exists():
        _merge(cfg, json.loads(USER_CFG.read_text(encoding="utf-8")))
    # 예전 설정 파일의 예시 계정(네이버아이디 등)은 지움
    cfg["accounts"] = [a for a in cfg.get("accounts", [])
                       if not ({a.get("user"), a.get("host"), a.get("client_id")} & PLACEHOLDERS)]
    return cfg


def save_config(cfg):
    USER_CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def get_keyring():
    import keyring
    if sys.platform == "win32":  # exe로 묶였을 때도 Windows 자격 증명 관리자를 쓰도록 고정
        try:
            from keyring.backends.Windows import WinVaultKeyring
            if not isinstance(keyring.get_keyring(), WinVaultKeyring):
                keyring.set_keyring(WinVaultKeyring())
        except Exception:
            pass
    return keyring
