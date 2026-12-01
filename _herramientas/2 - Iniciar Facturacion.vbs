'Abre ..\FactuPsyware.exe (lanzador unico). Funciona tambien desde
' una carpeta de red / NAS. La ventana queda visible para que, si algo
' falla, se pueda leer el error.
Set objShell = CreateObject("WScript.Shell")
Set objFSO = CreateObject("Scripting.FileSystemObject")
strRaiz = objFSO.GetParentFolderName(objFSO.GetParentFolderName(WScript.ScriptFullName))
objShell.CurrentDirectory = strRaiz
objShell.Run """" & strRaiz & "\FactuPsyware.exe""", 1, False
