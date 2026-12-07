"""바탕화면에 '메일 요약 위젯' 아이콘을 만든다. (처음 한 번만 실행)
사용법 (Anaconda Prompt):
    conda activate mail
    python make_shortcut.py            -> 바탕화면 아이콘
    python make_shortcut.py --startup  -> 바탕화면 아이콘 + Windows 시작 시 자동 실행"""
import base64, subprocess, sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from ui_parts import app_icon

BASE = Path(__file__).resolve().parent
app = QGuiApplication(sys.argv)
ico = BASE / "mail_widget.ico"
app_icon().pixmap(256, 256).save(str(ico), "ICO")

pyw = Path(sys.executable).with_name("pythonw.exe")  # 콘솔 창 없이 실행
folders = ["Desktop"] + (["Startup"] if "--startup" in sys.argv else [])
for fd in folders:
    ps = f"""$d=[Environment]::GetFolderPath('{fd}')
$l=(New-Object -ComObject WScript.Shell).CreateShortcut("$d\\메일 요약 위젯.lnk")
$l.TargetPath='{pyw}'
$l.Arguments='"{BASE / 'widget.py'}"'
$l.WorkingDirectory='{BASE}'
$l.IconLocation='{ico}'
$l.Save()
Write-Output "만듦: $d\\메일 요약 위젯.lnk"
"""
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
