; Built by packaging/build.py, which passes AppVersion and Source.

[Setup]
AppId={{6E2C0B7B-5C0A-4B57-9C5D-3C1E7A6D9F21}
AppName=DiscTuner
AppVersion={#AppVersion}
AppVerName=DiscTuner {#AppVersion}
AppPublisher=Fireball122
AppPublisherURL=https://github.com/Fireball122/DiscTuner
AppSupportURL=https://github.com/Fireball122/DiscTuner/issues
AppUpdatesURL=https://github.com/Fireball122/DiscTuner/releases
DefaultDirName={autopf}\DiscTuner
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile={#Source}\LICENSE
OutputBaseFilename=DiscTuner-{#AppVersion}-setup
SetupIconFile=..\disctuner\web\disctuner.ico
UninstallDisplayIcon={app}\DiscTuner.exe
VersionInfoVersion={#AppVersion}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Files a newer version no longer has must not linger beside the new ones.
Type: filesandordirs; Name: "{app}\disctuner"
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\DiscTuner"; Filename: "{app}\DiscTuner.exe"; AppUserModelID: "Fireball122.DiscTuner"
Name: "{autodesktop}\DiscTuner"; Filename: "{app}\DiscTuner.exe"; AppUserModelID: "Fireball122.DiscTuner"; Tasks: desktopicon

[Run]
Filename: "{app}\DiscTuner.exe"; Description: "{cm:LaunchProgram,DiscTuner}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Python's compiled files, and the test patterns, which can be 4.7 GB. Calibrations and settings stay.
Type: filesandordirs; Name: "{app}\disctuner"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{localappdata}\DiscTuner\patterns"
Type: filesandordirs; Name: "{localappdata}\DiscTuner\webview"
