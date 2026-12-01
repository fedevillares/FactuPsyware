@echo off
rem ============================================================
rem  Resetear password del usuario admin
rem  Abre ..\FactuPsyware.exe, que se encarga de todo. Funciona
rem  tambien desde una carpeta de red / NAS.
rem ============================================================
pushd "%~dp0.."
"%~dp0..\FactuPsyware.exe" --resetear-password
popd
