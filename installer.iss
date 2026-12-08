; Inno Setup 스크립트 — build.py가 자동으로 실행함 (직접 열어서 Compile 해도 됨)
; 결과: dist\MailWidget_Setup_<버전>.exe
#ifndef AppVer
  #define AppVer "2.3.2"
#endif

[Setup]
AppId={{3AE2EE44-D273-4185-9A6B-E8653FC5E705}
AppName=메일 요약 위젯
AppVersion={#AppVer}
AppPublisher=Mail Widget
DefaultDirName={localappdata}\Programs\MailWidget
DefaultGroupName=메일 요약 위젯
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=MailWidget_Setup_{#AppVer}
SetupIconFile=mail_widget.ico
UninstallDisplayIcon={app}\MailWidget.exe
UninstallDisplayName=메일 요약 위젯
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Languages]
#if FileExists(CompilerPath + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 아이콘 만들기"
Name: "startup"; Description: "Windows 시작 시 자동 실행"; Flags: unchecked

[Files]
Source: "dist\MailWidget\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\메일 요약 위젯"; Filename: "{app}\MailWidget.exe"
Name: "{userdesktop}\메일 요약 위젯"; Filename: "{app}\MailWidget.exe"; Tasks: desktopicon
Name: "{userstartup}\메일 요약 위젯"; Filename: "{app}\MailWidget.exe"; Tasks: startup

[Run]
Filename: "{app}\MailWidget.exe"; Description: "지금 실행"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im MailWidget.exe"; Flags: runhidden; RunOnceId: "KillMailWidget"

[UninstallDelete]
; 제거 시 설정·로그인 정보·캐시·일정까지 모두 삭제
Type: filesandordirs; Name: "{userappdata}\MailWidget"
