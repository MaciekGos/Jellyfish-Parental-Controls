# -*- mode: python ; coding: utf-8 -*-
"""Spec instalatora JellyfishSetup-Windowsx64.exe.

Rozni sie od zwyklego --onefile trzema rzeczami:
  * okno startowe (PyInstaller --splash) pokazywane przez bootloader od razu
    przy starcie, z animowanym paskiem postepu;
  * ten sam obraz startowy jest generowany przez installer/make_splash.py;
  * manifest requireAdministrator (uac_admin=True) jak w poprzednim CLI.

Instalator jest JEDNYM, samowystarczalnym plikiem: payload.zip jest
wbudowany w exe obok kodu instalatora. Dodatkowo w exe trafia payload.sha256
(skrot SHA-256 payloadu) i instalator weryfikuje nim rozpakowywane archiwum.
"""
import os

import PyInstaller.building.splash_templates as _splash_templates

ROOT = os.path.abspath(SPECPATH)
_PAYLOAD_ZIP = os.path.join(ROOT, "payload.zip")
_PAYLOAD_DIGEST = os.path.join(ROOT, "payload.sha256")
_DATAS = [
    (os.path.join(ROOT, "assets", "fonts"), "assets/fonts"),
    (os.path.join(ROOT, "assets", "logo.png"), "assets"),
    (os.path.join(ROOT, "assets", "icons", "icon.ico"), "assets/icons"),
]
if not os.path.isfile(_PAYLOAD_ZIP):
    raise SystemExit(
        "Brak payload.zip - najpierw uruchom 2_build_setup.bat "
        "(generuje go installer/make_payload.py)"
    )
_DATAS.append((_PAYLOAD_ZIP, "."))
if os.path.isfile(_PAYLOAD_DIGEST):
    _DATAS.append((_PAYLOAD_DIGEST, "."))


# ---------------------------------------------------------------------------
# Nakladka Tcl na skrypt splash: animowany pasek postepu.
# Wspolrzedne (1x) musza zgadzac sie z installer/make_splash.py:
#   BAR_X0=218, BAR_X1=572, BAR_Y=250, BAR_H=12.
# ---------------------------------------------------------------------------
_PROGRESS_TCL = r"""

# --- animated progress bar (custom overlay) --------------------------------
set _bar_x0 218
set _bar_x1 572
set _bar_y 250
set _bar_left [expr {$_bar_x0 + 6}]
set _bar_full [expr {$_bar_x1 - $_bar_x0 - 12}]
set _prog 0.0
set _prog_tick 0

.root.canvas create line $_bar_left $_bar_y $_bar_left $_bar_y \
    -fill #6d4aff -width 10 -capstyle round -tags prog_glow -state hidden
.root.canvas create line $_bar_left $_bar_y $_bar_left $_bar_y \
    -fill #c4b5fd -width 4 -capstyle round -tags prog_core -state hidden
.root.canvas create oval \
    [expr {$_bar_left - 4}] [expr {$_bar_y - 4}] \
    [expr {$_bar_left + 4}] [expr {$_bar_y + 4}] \
    -fill #f5f3ff -outline {} -tags prog_dot -state hidden

proc _splash_progress_tick {} {
    global _bar_left _bar_full _bar_y _prog _prog_tick
    incr _prog_tick
    set target 0.94
    if {$_prog < $target} {
        set _prog [expr {$_prog + (($target - $_prog) * 0.018) + 0.00035}]
        if {$_prog > $target} {
            set _prog $target
        }
    } else {
        set _prog [expr {$target + 0.025 * sin($_prog_tick * 0.11)}]
    }
    set w [expr {$_bar_full * $_prog}]
    set x1 [expr {$_bar_left + $w}]
    .root.canvas coords prog_glow $_bar_left $_bar_y $x1 $_bar_y
    .root.canvas coords prog_core $_bar_left $_bar_y $x1 $_bar_y
    .root.canvas coords prog_dot \
        [expr {$x1 - 4}] [expr {$_bar_y - 4}] \
        [expr {$x1 + 4}] [expr {$_bar_y + 4}]
    if {$_prog_tick == 1} {
        .root.canvas itemconfigure prog_glow -state normal
        .root.canvas itemconfigure prog_core -state normal
    }
    if {$_prog > 0.012} {
        .root.canvas itemconfigure prog_dot -state normal
    }
    after 40 _splash_progress_tick
}

after 120 _splash_progress_tick

# Instead of the default magenta transparency key, use a dark navy that matches
# the splash edges. This avoids a bright magenta fringe on anti-aliased corners.
wm attributes . -transparentcolor #0b1020
.root.canvas configure -background #0b1020
"""

_originalBuildScript = _splash_templates.build_script


def _buildScriptWithProgress(text_options=None, always_on_top=False):
    base = _originalBuildScript(text_options=text_options, always_on_top=always_on_top)
    return base + _PROGRESS_TCL


_splash_templates.build_script = _buildScriptWithProgress


a = Analysis(
    [os.path.join(ROOT, "installer", "setup_app.py")],
    pathex=[ROOT, os.path.join(ROOT, "installer")],
    binaries=[],
    datas=_DATAS,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

splash = Splash(
    os.path.join(ROOT, "assets", "setup_splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    minify_script=False,
    always_on_top=True,
    max_img_size=(760, 480),
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    [],
    name='JellyfishSetup-Windowsx64',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon=[os.path.join(ROOT, "assets", "icons", "icon.ico")],
)
