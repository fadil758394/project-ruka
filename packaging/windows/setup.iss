[Setup]
AppId=ProjectRuka.Windows
AppName=Project Ruka
AppVersion=0.1.0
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

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Project Ruka"; Filename: "{app}\runtime\python.exe"; Parameters: "-B launch.py"; WorkingDir: "{app}"

[Run]
Filename: "{app}\runtime\python.exe"; Parameters: "-B launch.py"; WorkingDir: "{app}"; Description: "Open Project Ruka"; Flags: postinstall nowait skipifsilent
