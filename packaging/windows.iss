#ifndef AppVersion
  #define AppVersion "0.0.1-rc1"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.1"
#endif
#define ProjectRoot AddBackslash(SourcePath) + ".."

[Setup]
AppId={{B617D7C3-6F04-4797-85CF-08DC5FB1C344}
AppName=Papercraft
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersionNumeric}
VersionInfoTextVersion={#AppVersion}
AppPublisher=Papercraft contributors
AppPublisherURL=https://github.com/aritroCoder/papercraft
DefaultDirName={localappdata}\Programs\Papercraft
DefaultGroupName=Papercraft
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#ProjectRoot}\artifacts
OutputBaseFilename=Papercraft-{#AppVersion}-windows-x64-setup
SetupIconFile={#ProjectRoot}\build\icons\papercraft.ico
UninstallDisplayIcon={app}\Papercraft.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#ProjectRoot}\dist\Papercraft\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Papercraft"; Filename: "{app}\Papercraft.exe"
Name: "{autodesktop}\Papercraft"; Filename: "{app}\Papercraft.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Papercraft.exe"; Description: "Open Papercraft"; Flags: nowait postinstall skipifsilent
