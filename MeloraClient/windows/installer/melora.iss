; Instalador de Melora para Windows (ADR-0046). Se compila con Inno Setup 6.3 o posterior:
;   iscc /DAppVersion=1.0.0 melora.iss
; Empaqueta la carpeta ENTERA de `flutter build windows --release` (el .exe, las DLL de los plugins y las de
; media_kit, y `data\`), así que ese build tiene que existir antes.

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif

[Setup]
; El AppId identifica la instalación entre versiones: NO debe cambiar nunca, o las actualizaciones no
; reconocerían la versión anterior y se instalarían como una aplicación distinta.
AppId={{33ADAE47-7323-46C7-A84C-92DEDB3CADF9}
AppName=Melora
AppVersion={#AppVersion}
AppVerName=Melora {#AppVersion}
AppPublisher=Melora
DefaultDirName={autopf}\Melora
DefaultGroupName=Melora
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\melora_client.exe
UninstallDisplayName=Melora
SetupIconFile=..\runner\resources\app_icon.ico
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
OutputDir=..\..\build\installer
OutputBaseFilename=Melora-{#AppVersion}-setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\build\windows\x64\runner\Release\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Melora"; Filename: "{app}\melora_client.exe"
Name: "{group}\{cm:UninstallProgram,Melora}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Melora"; Filename: "{app}\melora_client.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\melora_client.exe"; Description: "{cm:LaunchProgram,Melora}"; Flags: nowait postinstall skipifsilent
