; Papercraft 0.0.1-rc20 and earlier were a Qt app installed per user by Inno
; Setup. That install has its own uninstall entry and Start Menu shortcut, so
; the Electron installer would otherwise leave it in place beside the new app.
!define QT_PAPERCRAFT_UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\{B617D7C3-6F04-4797-85CF-08DC5FB1C344}_is1"

!macro removeQtPapercraft
  Push $0
  Push $1
  Push $2

  ReadRegStr $0 HKCU "${QT_PAPERCRAFT_UNINSTALL_KEY}" "UninstallString"
  ${If} $0 != ""
    DetailPrint "Removing the previous Papercraft (Qt) installation"
    ClearErrors
    ExecWait '$0 /VERYSILENT /SUPPRESSMSGBOXES /NORESTART' $1
    ${If} ${Errors}
      DetailPrint "Could not start the previous Papercraft uninstaller"
    ${Else}
      ; Inno Setup's uninstaller hands off to a copy of itself in %TEMP%.
      StrCpy $2 0
      ${Do}
        ClearErrors
        ReadRegStr $0 HKCU "${QT_PAPERCRAFT_UNINSTALL_KEY}" "UninstallString"
        ${If} ${Errors}
          ${ExitDo}
        ${EndIf}
        IntOp $2 $2 + 1
        ${If} $2 > 30
          DetailPrint "The previous Papercraft uninstaller did not finish (exit code $1)"
          ${ExitDo}
        ${EndIf}
        Sleep 1000
      ${Loop}
    ${EndIf}
    ClearErrors
  ${EndIf}

  Pop $2
  Pop $1
  Pop $0
!macroend

; Defining customUnInstallCheck replaces electron-builder's check of the
; previous Electron version's uninstall result, so that check is repeated
; here. It runs inside the install section before files are copied, in
; whichever process (elevated or not) performs the install.
!macro customUnInstallCheck
  ${If} ${Errors}
    DetailPrint `Uninstall was not successful. Not able to launch uninstaller!`
  ${ElseIf} $R0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "$(uninstallFailed): $R0"
    DetailPrint `Uninstall was not successful. Uninstaller error code: $R0.`
    SetErrorLevel 2
    Quit
  ${EndIf}
  !insertmacro removeQtPapercraft
!macroend
