[Setup]
AppId=ProjectRuka.Windows
AppName=Project Ruka
AppVersion=0.2.0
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
Name: "ai"; Description: "Download AI engines for this PC (internet required, several GB, models on first use)"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Project Ruka"; Filename: "{app}\runtime\python.exe"; Parameters: "-B launch.py"; WorkingDir: "{app}"

Name: "{userprograms}\Project Ruka AI Setup"; Filename: "{app}\runtime\python.exe"; Parameters: "-B setup_ai.py"; WorkingDir: "{app}"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\ai-v2"

[Run]
Filename: "{app}\runtime\python.exe"; Parameters: "-B setup_ai.py"; WorkingDir: "{app}"; Tasks: ai; Flags: skipifsilent; StatusMsg: "Downloading and verifying AI engines..."
Filename: "{app}\runtime\python.exe"; Parameters: "-B launch.py"; WorkingDir: "{app}"; Description: "Open Project Ruka"; Flags: postinstall nowait skipifsilent
