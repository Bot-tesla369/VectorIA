#!/usr/bin/env bash
# Instala VectorIA en macOS (crea ~/Applications/VectorIA.app y ~/.local/bin/vectoria).
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_BUNDLE="$HOME/Applications/VectorIA.app"
BIN="$HOME/.local/bin"

USE_SYSTEM=0
UNINSTALL=0
for arg in "$@"; do
  case "$arg" in
    --uninstall) UNINSTALL=1 ;;
    --system-python) USE_SYSTEM=1 ;;
    -h|--help)
      echo "Uso: ./install-macos.sh [--system-python | --uninstall]"
      echo "  --system-python  Usa el python3 del sistema en lugar de crear .venv"
      echo "  --uninstall      Elimina VectorIA.app y ~/.local/bin/vectoria (conserva tus datos)"
      exit 0
      ;;
    *)
      echo "Opción no reconocida: $arg (usa --help)" >&2
      exit 2
      ;;
  esac
done

if (( UNINSTALL )); then
  rm -rf "$APP_BUNDLE"
  rm -f "$BIN/vectoria"
  echo "✔ VectorIA desinstalado. Tus datos siguen en ~/Library/Application Support/VectorIA."
  exit 0
fi

PYTHON_SYS=""
for cand in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>/dev/null; then
      PYTHON_SYS="$(command -v "$cand")"
      break
    fi
  fi
done

if [[ -z "$PYTHON_SYS" ]]; then
  echo "Se requiere Python 3.11 o superior en macOS." >&2
  echo "Instálalo con Homebrew:  brew install python@3.13" >&2
  exit 1
fi

if (( USE_SYSTEM )); then
  PYTHON_BIN="$PYTHON_SYS"
else
  if [[ ! -d "$APP_DIR/.venv" ]]; then
    "$PYTHON_SYS" -m venv "$APP_DIR/.venv"
  fi
  PYTHON_BIN="$APP_DIR/.venv/bin/python"
  "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null
  if [[ -f "$APP_DIR/requirements.txt" ]]; then
    "$PYTHON_BIN" -m pip install -r "$APP_DIR/requirements.txt"
  else
    "$PYTHON_BIN" -m pip install "PyQt6>=6.4" "httpx>=0.24" "keyring>=23.0" "PyYAML>=6.0"
  fi
fi

missing=()
for mod in PyQt6 httpx keyring yaml; do
  "$PYTHON_BIN" -c "import $mod" 2>/dev/null || missing+=("$mod")
done
if (( ${#missing[@]} )); then
  echo "Faltan módulos de Python: ${missing[*]}" >&2
  echo "Ejecuta ./install-macos.sh (sin --system-python) para instalarlos en .venv." >&2
  exit 1
fi

mkdir -p "$BIN" "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

cat > "$BIN/vectoria" <<EOF
#!/usr/bin/env bash
app="$APP_DIR/main.py"
if [[ ! -f "\$app" ]]; then
  msg="VectorIA ya no está en $APP_DIR. Ejecuta ./install-macos.sh desde su carpeta actual."
  echo "\$msg" >&2
  osascript -e "display alert \"VectorIA\" message \"\$msg\" as critical" 2>/dev/null || true
  exit 1
fi
exec "$PYTHON_BIN" "\$app" "\$@"
EOF
chmod +x "$BIN/vectoria"

ICON_FILE="vectoria.svg"
cp "$APP_DIR/assets/vectoria.svg" "$APP_BUNDLE/Contents/Resources/vectoria.svg"
if command -v iconutil >/dev/null 2>&1 && command -v sips >/dev/null 2>&1; then
  TMP_ICON="$(mktemp -d)"
  PNG_BASE=""
  if command -v rsvg-convert >/dev/null 2>&1; then
    rsvg-convert -w 1024 -h 1024 "$APP_DIR/assets/vectoria.svg" -o "$TMP_ICON/base.png" 2>/dev/null && PNG_BASE="$TMP_ICON/base.png" || true
  elif "$PYTHON_BIN" -c "from PyQt6.QtGui import QImage" 2>/dev/null; then
    "$PYTHON_BIN" - "$APP_DIR/assets/vectoria.svg" "$TMP_ICON/base.png" <<'PYEOF' || true
import sys
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication
app = QApplication([])
r = QSvgRenderer(sys.argv[1])
img = QImage(1024, 1024, QImage.Format.Format_ARGB32)
img.fill(Qt.GlobalColor.transparent)
p = QPainter(img)
r.render(p)
p.end()
img.save(sys.argv[2], "PNG")
PYEOF
    [[ -f "$TMP_ICON/base.png" ]] && PNG_BASE="$TMP_ICON/base.png"
  fi
  if [[ -n "$PNG_BASE" ]]; then
    ICONSET="$TMP_ICON/vectoria.iconset"
    mkdir -p "$ICONSET"
    for sz in 16 32 128 256 512; do
      sips -z "$sz" "$sz" "$PNG_BASE" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null 2>&1 || true
      sz2=$((sz * 2))
      sips -z "$sz2" "$sz2" "$PNG_BASE" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null 2>&1 || true
    done
    if iconutil -c icns "$ICONSET" -o "$APP_BUNDLE/Contents/Resources/vectoria.icns" 2>/dev/null; then
      ICON_FILE="vectoria.icns"
    fi
  fi
  rm -rf "$TMP_ICON"
fi

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>VectorIA</string>
  <key>CFBundleDisplayName</key>
  <string>VectorIA</string>
  <key>CFBundleIdentifier</key>
  <string>io.vectoria.desktop</string>
  <key>CFBundleVersion</key>
  <string>0.1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>0.1.0</string>
  <key>CFBundleExecutable</key>
  <string>VectorIA</string>
  <key>CFBundleIconFile</key>
  <string>$ICON_FILE</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

cat > "$APP_BUNDLE/Contents/MacOS/VectorIA" <<EOF
#!/usr/bin/env bash
export PATH="/opt/homebrew/bin:/usr/local/bin:\$HOME/.local/bin:\$PATH"
app="$APP_DIR/main.py"
if [[ ! -f "\$app" ]]; then
  osascript -e "display alert \"VectorIA\" message \"VectorIA ya no está en $APP_DIR. Ejecuta ./install-macos.sh desde su carpeta actual.\" as critical" 2>/dev/null || true
  exit 1
fi
exec "$PYTHON_BIN" "\$app" "\$@"
EOF
chmod +x "$APP_BUNDLE/Contents/MacOS/VectorIA"

echo "✔ VectorIA instalado en $APP_BUNDLE y $BIN/vectoria"
echo "  Configuración/Datos: ~/Library/Application Support/VectorIA   Logs: ~/Library/Logs/VectorIA"
if [[ ":$PATH:" != *":$BIN:"* ]]; then
  echo "  Aviso: añade $BIN a tu PATH (~/.zshrc) para ejecutar 'vectoria' en terminal."
fi
