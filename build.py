"""배포 파일 만들기 (내 PC 또는 GitHub Actions에서 실행)
가장 쉬운 방법: build.bat 더블클릭 (PyInstaller·Inno Setup이 없으면 자동 설치)
직접 실행:
    conda activate mail
    pip install pyinstaller
    python build.py
결과 (dist 폴더):
    MailWidget\\MailWidget.exe         <- 설치 없이 폴더째 복사해서 실행 가능
    MailWidget_Setup_<버전>.exe        <- 다른 PC에 주는 설치 파일
    update_<버전>.zip, latest.json     <- 자동 업데이트용 (GitHub Release에 올림)
버전을 올리려면 paths.py의 VERSION을 바꾸고 다시 빌드.
라이브러리(requirements.txt)를 바꿨으면 base_version.txt 숫자도 1 올림 -> 기존 사용자에게 '새 설치 파일 필요' 안내."""
import hashlib, json, os, shutil, subprocess, sys, zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
CI = bool(os.environ.get("CI"))
if CI:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import PyInstaller.__main__
from PySide6.QtGui import QGuiApplication

from paths import VERSION
from ui_parts import app_icon

REPO = "LIM-YH/mail-widget"
tag = os.environ.get("GITHUB_REF_NAME", "")
if tag.startswith("v") and tag != f"v{VERSION}":
    sys.exit(f"태그({tag})와 paths.py VERSION(v{VERSION})이 다릅니다")

app = QGuiApplication(sys.argv)
app_icon().pixmap(256, 256).save("mail_widget.ico", "ICO")

sep = os.pathsep
args = ["launcher.py", "--name", "MailWidget", "--noconsole", "--onedir", "--noconfirm", "--clean",
        "--icon", "mail_widget.ico",
        "--add-data", f"config.default.json{sep}.", "--add-data", f"base_version.txt{sep}.",
        "--hidden-import", "widget",
        "--collect-data", "googleapiclient", "--collect-data", "httplib2",
        "--hidden-import", "keyring.backends.Windows", "--copy-metadata", "keyring",
        "--exclude-module", "torch", "--exclude-module", "transformers", "--exclude-module", "peft"]
if Path("credentials.json").exists():  # 내 Gmail API 앱 정보를 같이 배포 (다른 PC에서 'Gmail (Google 로그인)' 사용 가능)
    args += ["--add-data", f"credentials.json{sep}."]
    print("credentials.json 포함")
PyInstaller.__main__.run(args)
print(f"\n실행 파일: {BASE / 'dist' / 'MailWidget' / 'MailWidget.exe'}")

# ----- 자동 업데이트용 코드 묶음 + latest.json -----
SKIP = {"build.py", "launcher.py", "make_shortcut.py"}
zname = f"update_{VERSION}.zip"
with zipfile.ZipFile(BASE / "dist" / zname, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(BASE.glob("*.py")):
        if f.name not in SKIP:
            z.write(f, f.name)
    z.write("config.default.json")
raw = (BASE / "dist" / zname).read_bytes()
url = f"https://github.com/{REPO}/releases/download/v{VERSION}"
latest = {"version": VERSION, "base": int(Path("base_version.txt").read_text().strip()),
          "zip": f"{url}/{zname}", "sha256": hashlib.sha256(raw).hexdigest(),
          "setup": f"{url}/MailWidget_Setup_{VERSION}.exe"}
(BASE / "dist" / "latest.json").write_text(json.dumps(latest, indent=1), encoding="utf-8")
print(f"업데이트 묶음: dist\\{zname} ({len(raw) // 1024} KB), dist\\latest.json")

# ----- 설치 파일 (Inno Setup) -----
cands = [shutil.which("ISCC"), r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe",
         os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")]
iscc = next((c for c in cands if c and Path(c).exists()), None)
if not iscc and not CI and shutil.which("winget"):  # 없으면 자동 설치 시도 (처음 한 번)
    print("\nInno Setup 6 설치 중 (winget)…")
    subprocess.run(["winget", "install", "-e", "--id", "JRSoftware.InnoSetup",
                    "--accept-package-agreements", "--accept-source-agreements"])
    iscc = next((c for c in cands[1:] if c and Path(c).exists()), None)
if iscc:
    subprocess.run([iscc, f"/DAppVer={VERSION}", "installer.iss"], check=True)
    print(f"\n설치 파일: {BASE / 'dist' / f'MailWidget_Setup_{VERSION}.exe'}")
elif CI:
    sys.exit("Inno Setup(ISCC)을 찾지 못했습니다")
else:
    print("\nInno Setup이 없어 설치 파일은 만들지 않았습니다. (dist\\MailWidget 폴더를 통째로 복사해도 실행됩니다)")
