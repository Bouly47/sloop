# Recette PyInstaller : un .exe sous Windows, un .app sous Mac, un fichier exécutable sous Linux.
import os
import re
import sys

version = re.search(r'^VERSION = "(.+)"', open("sloop.py", encoding="utf-8").read(), re.M)[1]
infos = None
if sys.platform == "win32":  # créateur et version affichés dans les propriétés du fichier .exe
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)
    n = tuple(int(x) for x in version.split(".")) + (0,)
    textes = {"CompanyName": "Nordily", "FileDescription": "Sloop", "FileVersion": version, "ProductName": "Sloop",
              "ProductVersion": version, "LegalCopyright": "© 2026 Nordily", "OriginalFilename": "Sloop.exe"}
    infos = VSVersionInfo(ffi=FixedFileInfo(filevers=n, prodvers=n), kids=[
        StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in textes.items()])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])
a = Analysis(["sloop.py"], hiddenimports=["tkinter", "tkinter.filedialog"])
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Sloop", console=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="Sloop")
    app = BUNDLE(coll, name="Sloop.app", icon="icones/sloop.icns", bundle_identifier="local.sloop",
                 version=version, info_plist={"LSUIElement": True, "NSHighResolutionCapable": True,
                                               "NSHumanReadableCopyright": "© 2026 Nordily"})
elif sys.platform == "win32" and os.environ.get("SLOOP_DOSSIER"):
    # Version « dossier » pour Windows : le programme et ses fichiers côte à côte, rien à décompresser.
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Sloop", console=False, upx=False,
              icon="icones/sloop.ico", version=infos)
    coll = COLLECT(exe, a.binaries, a.datas, name="Sloop", upx=False)
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="Sloop", console=False, upx=False,
              icon="icones/sloop.ico" if sys.platform == "win32" else None, version=infos)
