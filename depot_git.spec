# Recette PyInstaller : un .exe sous Windows, un .app sous Mac, un fichier exécutable sous Linux.
import re
import sys

version = re.search(r'^VERSION = "(.+)"', open("depot_git.py", encoding="utf-8").read(), re.M)[1]
a = Analysis(["depot_git.py"], hiddenimports=["tkinter", "tkinter.filedialog"])
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Sloop", console=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="Sloop")
    app = BUNDLE(coll, name="Sloop.app", icon="icones/sloop.icns", bundle_identifier="local.sloop",
                 version=version, info_plist={"LSUIElement": True, "NSHighResolutionCapable": True})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="Sloop", console=False, upx=False,
              icon="icones/sloop.ico" if sys.platform == "win32" else None)
