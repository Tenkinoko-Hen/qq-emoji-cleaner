# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import PySide6

block_cipher = None
project_root = Path(SPECPATH)

excluded_modules = [
    "cv2",
    "opencv-python-headless",
    "PIL._avif",
    "PIL._tkinter_finder",
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtRemoteObjects",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtXml",
    "PySide6.QtStateMachine",
    "PySide6.QtScxml",
    "PySide6.QtHttpServer",
    "tkinter",
    "unittest",
    "pytest",
    "matplotlib",
    "scipy",
]

pyside_dir = Path(PySide6.__file__).resolve().parent
imageformats_dir = pyside_dir / "plugins" / "imageformats"
extra_binaries = []
if imageformats_dir.is_dir():
    for dll in imageformats_dir.glob("*.dll"):
        if dll.name.lower() in {"qgif.dll", "qjpeg.dll", "qwebp.dll", "qico.dll", "qwbmp.dll"}:
            extra_binaries.append((str(dll), "PySide6/plugins/imageformats"))

a = Analysis(
    ["main.py"],
    pathex=[str(project_root)],
    binaries=extra_binaries,
    datas=[
        (str(project_root / "assets" / "app_icon.ico"), "assets"),
    ],
    hiddenimports=[
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "mss.windows",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    noarchive=False,
    optimize=0,
)

_BLOAT_PREFIXES = (
    "cv2",
    "opencv",
    "_avif",
    "qdirect2d",
    "qtiff",
    "qt6webengine",
    "qt6pdf",
    "qt6quick",
    "qt6qml",
    "qt63d",
    "qt6multimedia",
    "qt6charts",
    "qt6designer",
    "qt6datavisualization",
    "qt6graphs",
    "qt6sql",
    "qt6network",
    "qt6bluetooth",
    "qt6spatialaudio",
    "qt6texttospeech",
    "qt6virtualkeyboard",
    "qt6opengl",
    "qt6svg",
    "opengl32sw",
    "d3dcompiler",
    "libcrypto",
    "libssl",
)


def _keep_binary(entry) -> bool:
    name = Path(entry[0]).name.lower()
    for p in _BLOAT_PREFIXES:
        if name.startswith(p):
            return False
    return True


def _keep_data(entry) -> bool:
    dest = entry[0].replace("\\", "/").lower()
    if "/translations/" in dest or dest.startswith("pyside6/translations"):
        return False
    if "/qml/" in dest or dest.startswith("pyside6/qml"):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# 1) Single-file EXE with instant Splash Screen
splash = Splash(
    str(project_root / "assets" / "splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    minify_script=True,
    always_on_top=True,
)

exe_onefile = EXE(
    pyz,
    a.scripts,
    splash,
    splash.binaries,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="QQ表情管家",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(project_root / "assets" / "app_icon.ico"),
    version=str(project_root / "build" / "version_info.txt"),
)

# 2) Zero-unpack Portable Folder (instant launch < 1s)
exe_onedir = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="QQ表情管家",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(project_root / "assets" / "app_icon.ico"),
    version=str(project_root / "build" / "version_info.txt"),
)

coll = COLLECT(
    exe_onedir,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="QQ表情管家-便携版",
)
