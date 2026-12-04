; مثبّت صِيغة لويندوز — يثبت للمستخدم الحالي بدون صلاحيات مدير
#define AppVer GetEnv("SIGHA_VERSION")
#if AppVer == ""
  #define AppVer "1.0.0"
#endif

[Setup]
AppId={{8C2F4A61-5B1E-4D7A-9E3C-51A9F0B7D2E4}
AppName=Sigha - صيغة
AppVersion={#AppVer}
AppPublisher=أمجد الردادي
AppPublisherURL=https://github.com/amjad6489/sigha
DefaultDirName={localappdata}\Programs\Sigha
DefaultGroupName=صيغة
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Sigha-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\Sigha.exe
Compression=lzma2/ultra
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "ar"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\Sigha\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\صيغة"; Filename: "{app}\Sigha.exe"
Name: "{autodesktop}\صيغة"; Filename: "{app}\Sigha.exe"; Tasks: desktopicon
; يظهر في قائمة "إرسال إلى" بالزر اليمين على أي ملف
Name: "{usersendto}\صيغة"; Filename: "{app}\Sigha.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Sigha"; ValueData: """{app}\Sigha.exe"""; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Sigha.exe"; Description: "{cm:LaunchProgram,صيغة}"; Flags: nowait postinstall skipifsilent
; بعد التحديث التلقائي (تثبيت صامت) تفتح الأداة من جديد
Filename: "{app}\Sigha.exe"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "taskkill"; Parameters: "/IM Sigha.exe /F"; Flags: runhidden; RunOnceId: "KillSigha"
