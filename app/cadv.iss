; Установщик программы cadv для Windows (Inno Setup 6). Собирается в .github/workflows/app.yml:
;   iscc /DAppVersion=0.6.0 app\cadv.iss   (рядом dist\cadv — результат PyInstaller, с uv.exe и git\)
; Ставится без прав администратора в %LOCALAPPDATA%\Programs\cadv, ярлыки в «Пуске» и на рабочем столе.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6C1E3F0A-2B7D-4C59-9E3A-0C0AD0000001}
AppName=cadv
AppVersion={#AppVersion}
AppPublisher=cadv
AppComments=Версии CAD-проектов компании
DefaultDirName={localappdata}\Programs\cadv
DefaultGroupName=cadv
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
OutputDir=..\out
OutputBaseFilename=cadv-setup-windows
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\cadv.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Ярлык на рабочем столе"; GroupDescription: "Ярлыки:"

[Files]
Source: "..\dist\cadv\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\cadv"; Filename: "{app}\cadv.exe"
Name: "{userdesktop}\cadv"; Filename: "{app}\cadv.exe"; Tasks: desktopicon

[Registry]
; ссылки cadv:// с сайта («Открыть в Fusion/SolidWorks/КОМПАС») — через программу, без окна консоли
Root: HKCU; Subkey: "Software\Classes\cadv"; ValueType: string; ValueData: "URL:cadv"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\cadv"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\cadv\shell\open\command"; ValueType: string; ValueData: """{app}\cadv.exe"" open-url ""%1"""

[Run]
Filename: "{app}\cadv.exe"; Description: "Запустить cadv"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Python, build123d и cadv, которые программа поставила сама (проекты сотрудника не трогаем)
Type: filesandordirs; Name: "{localappdata}\cadv-app"
