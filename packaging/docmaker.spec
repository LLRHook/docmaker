# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for Docmaker desktop application.

Build with:
    pyinstaller packaging/docmaker.spec

Or use the build script:
    python packaging/scripts/build.py
"""

import os
import platform
import re
from pathlib import Path

# Determine paths
SPEC_DIR = Path(SPECPATH)
PROJECT_ROOT = SPEC_DIR.parent
PACKAGING_DIR = PROJECT_ROOT / "packaging"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
ICONS_DIR = PACKAGING_DIR / "icons"

# Tags include "v" while manual builds accept the version directly.
# Windows and macOS also require a numeric component for the file version.
version = os.environ.get("DOCMAKER_BUILD_VERSION", "1.0.0").removeprefix("v")
match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.+-]+)?", version)
if not match:
    raise ValueError("Expected a release version such as 1.2.3 or v1.2.3-rc.1")
parts = tuple(int(component) for component in match.groups())
if any(component > 65535 for component in parts):
    raise ValueError("File version components must fit in 16 bits")
numeric_version = ".".join(map(str, parts))

# Platform detection
IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"
IS_LINUX = platform.system() == "Linux"

# Icon paths
if IS_WINDOWS:
    ICON_FILE = ICONS_DIR / "docmaker.ico"
elif IS_MACOS:
    ICON_FILE = ICONS_DIR / "docmaker.icns"
else:
    ICON_FILE = ICONS_DIR / "docmaker.png"

# Convert to string and check existence
ICON_PATH = str(ICON_FILE) if ICON_FILE.exists() else None

# Hidden imports for all docmaker modules and dependencies
hidden_imports = [
    # Docmaker modules
    "docmaker",
    "docmaker.app",
    "docmaker.app.main",
    "docmaker.app.ipc",
    "docmaker.cli",
    "docmaker.config",
    "docmaker.models",
    "docmaker.crawler",
    "docmaker.cache",
    "docmaker.llm",
    "docmaker.pipeline",
    "docmaker.parser",
    "docmaker.parser.registry",
    "docmaker.parser.base",
    "docmaker.parser.go_parser",
    "docmaker.parser.java_parser",
    "docmaker.parser.javascript_parser",
    "docmaker.parser.kotlin_parser",
    "docmaker.parser.python_parser",
    "docmaker.parser.typescript_parser",
    "docmaker.generator",
    "docmaker.generator.linker",
    "docmaker.generator.markdown",
    # Tree-sitter grammars
    "tree_sitter",
    "tree_sitter_go",
    "tree_sitter_java",
    "tree_sitter_javascript",
    "tree_sitter_kotlin",
    "tree_sitter_python",
    "tree_sitter_typescript",
    # Pyloid and PySide6
    "pyloid",
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "PySide6.QtNetwork",
    # Other dependencies
    "yaml",
    "click",
    "httpx",
    "pathspec",
    "rich",
    "rich.console",
    "rich.progress",
    "rich.table",
]

# Data files to bundle
datas = []

# Add frontend dist if it exists
if FRONTEND_DIST.exists():
    datas.append((str(FRONTEND_DIST), "frontend"))

# Add icon PNG for runtime icon (Qt uses PNG, not ICO for runtime)
ICON_PNG = ICONS_DIR / "docmaker.png"
if ICON_PNG.exists():
    datas.append((str(ICON_PNG), "icons"))

# Analysis
a = Analysis(
    [str(PACKAGING_DIR / "launcher.py")],
    pathex=[str(PROJECT_ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude unnecessary modules to reduce size
        "tkinter",
        "matplotlib",
        "numpy",
        "pandas",
        "scipy",
        "PIL",  # Only needed for icon conversion, not runtime
        "cairosvg",
    ],
    noarchive=False,
    optimize=0,
)

# The Windows Qt wheel ships the debug and release WebEngine packs
# together. Keep the standard files and all locales in this release build.
if IS_WINDOWS:
    destinations = {dest for dest, _, _ in a.datas}

    def duplicate_debug_pack(dest):
        path = Path(dest)
        return (
            path.name.startswith("qtwebengine_")
            and path.name.endswith(".debug.pak")
            and str(path.with_name(path.name.replace(".debug.pak", ".pak"))) in destinations
        )

    a.datas = [item for item in a.datas if not duplicate_debug_pack(item[0])]

pyz = PYZ(a.pure)

# Platform-specific executable settings
exe_kwargs = {
    "name": "Docmaker",
    "debug": False,
    "bootloader_ignore_signals": False,
    "strip": False,
    "upx": True,
    "console": False,  # GUI application, no console window
    "disable_windowed_traceback": False,
    "argv_emulation": False,
    "target_arch": None,
    "codesign_identity": None,
    "entitlements_file": None,
}

if ICON_PATH:
    exe_kwargs["icon"] = ICON_PATH

# Windows-specific: version info
if IS_WINDOWS:
    version_file = PACKAGING_DIR / "version_info.txt"
    if version_file.exists():
        # Generate the resource in the build directory, leaving tracked sources intact.
        template = version_file.read_text(encoding="utf-8")
        rendered = template.replace("@FILE_VERSION@", str((*parts, 0)))
        rendered = rendered.replace("@PRODUCT_VERSION@", version)
        resource = Path(workpath) / "windows-version.txt"
        resource.write_text(rendered, encoding="utf-8")
        exe_kwargs["version"] = str(resource)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    **exe_kwargs,
)

# Collect all files for distribution
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Docmaker",
)

# macOS: Create app bundle
if IS_MACOS:
    app = BUNDLE(
        coll,
        name="Docmaker.app",
        icon=ICON_PATH,
        bundle_identifier="com.docmaker.app",
        info_plist={
            "CFBundleName": "Docmaker",
            "CFBundleDisplayName": "Docmaker",
            "CFBundleGetInfoString": "Code-to-Knowledge Pipeline",
            "CFBundleIdentifier": "com.docmaker.app",
            "CFBundleVersion": numeric_version,
            "CFBundleShortVersionString": numeric_version,
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,  # Support dark mode
            "LSMinimumSystemVersion": "10.15",
        },
    )
