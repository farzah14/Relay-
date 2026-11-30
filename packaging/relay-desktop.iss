#if PREPROCVER < EncodeVer(6, 3, 0)
  #error Inno Setup 6.3 or later is required to build Relay Desktop.
#endif

[Setup]
AppId=RelayDesktop.Windows
AppName=Relay Desktop
AppVersion={#RelayVersion}
DefaultDirName={localappdata}\Programs\Relay Desktop
DefaultGroupName=Relay Desktop
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.22000
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
UninstallDisplayIcon={app}\Relay-Desktop.exe
OutputBaseFilename=Relay-Desktop-Windows-x64-Setup
RestartApplications=no

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Relay Desktop"; Filename: "{app}\Relay-Desktop.exe"
