@echo off
rem ============================================================
rem  FactuPsyware PRODUCCION.bat (igual que FactuPsyware.bat)
rem  Abre FactuPsyware.exe, que se encarga de todo (entorno de
rem  Python, dependencias, base de datos, servidor y navegador).
rem  Funciona tambien desde una carpeta de red / NAS.
rem  El entorno de AFIP (PRUEBA o REAL) se elige al emitir cada
rem  factura, dentro de la aplicacion.
rem ============================================================
pushd "%~dp0"
"%~dp0FactuPsyware.exe" 
popd
