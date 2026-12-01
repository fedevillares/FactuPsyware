@echo off
rem ============================================================
rem  Instalar: FactuPsyware.exe instala solo lo que falte
rem  Abre ..\FactuPsyware.exe, que se encarga de todo. Funciona
rem  tambien desde una carpeta de red / NAS.
rem ============================================================
pushd "%~dp0.."
"%~dp0..\FactuPsyware.exe" 
popd
