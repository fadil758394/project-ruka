[Setup]
AppId=ProjectRuka.Windows
AppName=Project Ruka
AppVersion=0.3.1
SetupIconFile=Ruka.ico
UninstallDisplayIcon={app}\Ruka.ico
DefaultDirName={localappdata}\Programs\Project Ruka
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
OutputDir=..\..\outputs\release
OutputBaseFilename=Project-Ruka-Setup
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayName=Project Ruka
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a Project Ruka Studio desktop shortcut"
Name: "ai"; Description: "Download AI engines for this PC (internet required, several GB, models on first use)"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userdesktop}\Project Ruka Studio"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B desktop.pyw"; WorkingDir: "{app}"; IconFilename: "{app}\Ruka.ico"; Tasks: desktopicon
Name: "{userprograms}\Project Ruka Browser"; Filename: "{app}\runtime\python.exe"; Parameters: "-B launch.py"; WorkingDir: "{app}"; IconFilename: "{app}\Ruka.ico"
Name: "{userprograms}\Project Ruka"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B desktop.pyw"; WorkingDir: "{app}"; IconFilename: "{app}\Ruka.ico"

Name: "{userprograms}\Project Ruka AI Setup"; Filename: "{app}\runtime\python.exe"; Parameters: "-B setup_ai.py"; WorkingDir: "{app}"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\ai-v2"

[Run]
Filename: "{app}\runtime\python.exe"; Parameters: "-B setup_ai.py"; WorkingDir: "{app}"; Tasks: ai; Flags: skipifsilent; StatusMsg: "Downloading and verifying AI engines..."
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B desktop.pyw"; WorkingDir: "{app}"; Description: "Open Project Ruka"; Flags: postinstall nowait skipifsilent
