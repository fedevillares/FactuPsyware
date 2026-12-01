@echo off
rem ============================================================
rem  Iniciar Facturacion (el entorno REAL se elige al emitir cada factura)
rem  Abre ..\FactuPsyware.exe, que se encarga de todo. Funciona
rem  tambien desde una carpeta de red / NAS.
rem ============================================================
pushd "%~dp0.."
"%~dp0..\FactuPsyware.exe" 
popd
