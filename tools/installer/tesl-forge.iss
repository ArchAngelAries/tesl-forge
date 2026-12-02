; TESL Forge installer (Inno Setup 6). Built by tools/build_installer.py, which passes the version and folders:
;   ISCC /DAppVersion=x.y.z /DSourceDir=<PyInstaller app folder> /DOutDir=<output> tesl-forge.iss
; Installs for the current user (no administrator prompt) into %LOCALAPPDATA%\Programs\TESL Forge.
; Mods and the workspace live in Documents\TESL Forge. The uninstaller asks whether to remove them too (No by default).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6C1E0B53-8F43-4C35-9B61-2F3B8C7E5A10}
AppName=TESL Forge
AppVersion={#AppVersion}
AppVerName=TESL Forge {#AppVersion}
AppPublisher=ArchAngelAries
AppPublisherURL=https://ko-fi.com/archangelaries
AppSupportURL=https://www.patreon.com/c/ArchAngelAries
DefaultDirName={autopf}\TESL Forge
DefaultGroupName=TESL Forge
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutDir}
OutputBaseFilename=TESL-Forge-Setup-{#AppVersion}
SetupIconFile=..\..\tesl_suite\web\icon.ico
UninstallDisplayIcon={app}\TESL Forge.exe
UninstallDisplayName=TESL Forge
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\LICENSE
InfoBeforeFile=..\..\DISCLAIMER.md

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\TESL Forge"; Filename: "{app}\TESL Forge.exe"; AppUserModelID: "ArchAngelAries.TESLForge"
Name: "{group}\Uninstall TESL Forge"; Filename: "{uninstallexe}"
Name: "{autodesktop}\TESL Forge"; Filename: "{app}\TESL Forge.exe"; Tasks: desktopicon; AppUserModelID: "ArchAngelAries.TESLForge"

[Run]
Filename: "{app}\TESL Forge.exe"; Description: "Open TESL Forge"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
{ At uninstall, the user chooses whether to also remove their TESL Forge data: Documents\TESL Forge (mods, settings,
  workspace). Keeping it is the default. Only that one folder is ever deleted, named through Inno Setup's own constant
  for the user's Documents (never a path from a file or the environment), and never if it looks like a development copy
  or a game folder, or is a link or junction to another place. The pointer %APPDATA%\TESL Forge\location.txt is removed only if it names that same folder. }
var
  RemoveData: Boolean;

function DataFolder(): String;
begin
  Result := ExpandConstant('{userdocs}\TESL Forge');
end;

{ A symbolic link or a junction (FILE_ATTRIBUTE_REPARSE_POINT): deleting through it would delete what is inside its
  target, outside Documents. }
function IsLinkedFolder(Folder: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if FindFirst(Folder, FindRec) then
  try
    Result := (FindRec.Attributes and $400) <> 0;
  finally
    FindClose(FindRec);
  end;
end;

function SafeToRemove(Folder: String): Boolean;
begin
  Result := DirExists(Folder) and not IsLinkedFolder(Folder)
    and not DirExists(Folder + '\tesl_suite') and not DirExists(Folder + '\.git')
    and not DirExists(Folder + '\The Elder Scrolls Legends_Data') and not DirExists(Folder + '\BepInEx')
    and not FileExists(Folder + '\The Elder Scrolls Legends.exe');
end;

function SameFolder(A, B: String): Boolean;
begin
  A := Trim(A); B := Trim(B);
  if (Length(A) > 0) and (A[Length(A)] = '\') then A := Copy(A, 1, Length(A) - 1);
  if (Length(B) > 0) and (B[Length(B)] = '\') then B := Copy(B, 1, Length(B) - 1);
  Result := (A <> '') and (CompareText(A, B) = 0);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Folder, PointerFile: String;
  Pointer: AnsiString;
begin
  Folder := DataFolder();
  if CurUninstallStep = usUninstall then
  begin
    RemoveData := False;
    if UninstallSilent() then Exit;          { a silent uninstall always keeps the data }
    if not SafeToRemove(Folder) then Exit;
    RemoveData := MsgBox('Also remove your TESL Forge mods and settings?' + #13#10#13#10 +
      'They are kept in Documents\TESL Forge (' + Folder + ').' + #13#10#13#10 +
      'Yes: delete that folder too, with every mod and setting in it. This can''t be undone.' + #13#10 +
      'No: keep it (you can delete it yourself later, or use it again if you reinstall TESL Forge).',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end;
  if (CurUninstallStep = usPostUninstall) and RemoveData and SafeToRemove(Folder) then
  begin
    DelTree(Folder, True, True, True);
    PointerFile := ExpandConstant('{userappdata}\TESL Forge\location.txt');
    if LoadStringFromFile(PointerFile, Pointer) and SameFolder(Pointer, Folder) then
    begin
      DeleteFile(PointerFile);
      RemoveDir(ExpandConstant('{userappdata}\TESL Forge'));   { only if it is now empty }
    end;
  end;
end;
