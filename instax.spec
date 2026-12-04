# PyInstaller spec for Instax Link PC (Windows and macOS).
# Build with:  pyinstaller --noconfirm --clean instax.spec
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

APP_NAME = "Instax Link PC"
VERSION = "1.0.0"
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

datas = [("assets/icon.png", "assets")]
binaries = []
hiddenimports = collect_submodules("bleak") + ["PIL._tkinter_finder", "PIL.ImageTk"]
if IS_WIN:
    hiddenimports += collect_submodules("winrt")  # bleak's WinRT Bluetooth backend

# Optional HEIC support
try:
    d, b, h = collect_all("pillow_heif")
    datas += d
    binaries += b
    hiddenimports += h
except Exception:
    pass

a = Analysis(
    ["instax_app.py"],
    pathex=["."],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["numpy", "matplotlib", "scipy", "pandas"],
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    icon="assets/icon.ico" if IS_WIN else "assets/icon.icns",
)

coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME)

if IS_MAC:
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon="assets/icon.icns",
        bundle_identifier="tv.colormatters.instaxlinkpc",
        version=VERSION,
        info_plist={
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            # Required: macOS terminates apps that use Bluetooth without this key
            "NSBluetoothAlwaysUsageDescription":
                "Instax Link PC uses Bluetooth to send photos to your Instax printer.",
        },
    )
