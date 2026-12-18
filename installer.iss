#define MyAppName "JARVIS AI"
#define MyAppVersion "0.9.0"
#define MyAppPublisher "JARVIS AI Project"
#define MyAppExeName "JARVIS.exe"

[Setup]
AppId={{B1E3D349-64A6-4D0A-9D30-85F9F70B37A2}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\JARVIS AI
DefaultGroupName={#MyAppName}
OutputDir=installer-output
OutputBaseFilename=JARVIS_AI_Setup_v{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "dist\JARVIS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JARVIS AI"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\JARVIS AI"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch JARVIS AI"; Flags: postinstall nowait skipifsilent
