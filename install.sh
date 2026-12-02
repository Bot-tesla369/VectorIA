#!/usr/bin/env bash
# Instala VectorIA en el menú de aplicaciones del usuario en Linux (Fedora, Debian/Ubuntu, Arch).
# En macOS delega a install-macos.sh. Usa Python del sistema o un entorno virtual con --venv.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" == "Darwin" ]]; then
  if [[ -x "$APP_DIR/install-macos.sh" ]]; then
    exec "$APP_DIR/install-macos.sh" "$@"
  fi
  echo "En macOS ejecuta ./install-macos.sh" >&2
  exit 1
fi

APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"

USE_VENV=0
UNINSTALL=0
for arg in "$@"; do
  case "$arg" in
    --uninstall) UNINSTALL=1 ;;
    --venv) USE_VENV=1 ;;
    -h|--help)
      echo "Uso: ./install.sh [--venv | --uninstall]"
      echo "  --venv       Crea un entorno virtual local (.venv) e instala dependencias con pip"
      echo "  --uninstall  Elimina el lanzador y la entrada del menú (conserva tus datos)"
      exit 0
      ;;
    *)
      echo "Opción no reconocida: $arg (usa --help)" >&2
      exit 2
      ;;
  esac
done

if (( UNINSTALL )); then
  rm -f "$APPS/vectoria.desktop" "$ICONS/vectoria.svg" "$BIN/vectoria"
  update-desktop-database "$APPS" 2>/dev/null || true
  gtk-update-icon-cache "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
  kbuildsycoca6 2>/dev/null || true
  echo "✔ Lanzador de VectorIA eliminado. Tus datos siguen en ~/.local/share/vectoria y ~/.config/vectoria."
  exit 0
fi

detect_distro() {
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    local ids="${ID:-} ${ID_LIKE:-}"
    if [[ "$ids" == *arch* || "$ids" == *manjaro* || "$ids" == *endeavouros* || "$ids" == *cachyos* ]]; then
      echo "arch"; return
    fi
    if [[ "$ids" == *debian* || "$ids" == *ubuntu* || "$ids" == *linuxmint* || "$ids" == *pop* ]]; then
      echo "debian"; return
    fi
    if [[ "$ids" == *fedora* || "$ids" == *rhel* || "$ids" == *centos* || "$ids" == *nobara* ]]; then
      echo "fedora"; return
    fi
  fi
  if command -v pacman >/dev/null 2>&1; then echo "arch"
  elif command -v apt-get >/dev/null 2>&1; then echo "debian"
  elif command -v dnf >/dev/null 2>&1; then echo "fedora"
  else echo "linux"
  fi
}

PYTHON_BIN="python3"
if (( USE_VENV )); then
  if ! command -v python3 >/dev/null 2>&1; then
    echo "No se encontró python3. Instálalo primero desde tu gestor de paquetes." >&2
    exit 1
  fi
  if [[ ! -d "$APP_DIR/.venv" ]]; then
    python3 -m venv "$APP_DIR/.venv"
  fi
  PYTHON_BIN="$APP_DIR/.venv/bin/python"
  "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null
  if [[ -f "$APP_DIR/requirements.txt" ]]; then
    "$PYTHON_BIN" -m pip install -r "$APP_DIR/requirements.txt"
  else
    "$PYTHON_BIN" -m pip install "PyQt6>=6.4" "httpx>=0.24" "keyring>=23.0" "PyYAML>=6.0"
  fi
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "No se encontró python3." >&2
  exit 1
fi

missing=()
for mod in PyQt6 httpx keyring yaml; do
  "$PYTHON_BIN" -c "import $mod" 2>/dev/null || missing+=("$mod")
done
if (( ${#missing[@]} )); then
  distro="$(detect_distro)"
  echo "Faltan módulos de Python: ${missing[*]}"
  case "$distro" in
    fedora)
      echo "Instálalos en Fedora con:"
      echo "  sudo dnf install python3-pyqt6 python3-httpx python3-keyring python3-pyyaml"
      ;;
    debian)
      echo "Instálalos en Debian/Ubuntu con:"
      echo "  sudo apt update && sudo apt install -y python3-pyqt6 python3-httpx python3-keyring python3-yaml"
      echo "  (para llavero seguro en escritorio sin KDE: sudo apt install -y gnome-keyring)"
      ;;
    arch)
      echo "Instálalos en Arch Linux con:"
      echo "  sudo pacman -S --needed python-pyqt6 python-httpx python-keyring python-yaml"
      echo "  (asegúrate de tener un llavero activo: kwallet o gnome-keyring)"
      ;;
    *)
      echo "Instala PyQt6, httpx, keyring y PyYAML con tu gestor de paquetes."
      ;;
  esac
  echo "O ejecuta con entorno virtual aislado:  ./install.sh --venv"
  exit 1
fi

mkdir -p "$APPS" "$ICONS" "$BIN"
cp "$APP_DIR/assets/vectoria.svg" "$ICONS/vectoria.svg"

# Si mueves la carpeta, el lanzador lo dice en vez de fallar en silencio.
cat > "$BIN/vectoria" <<EOF
#!/usr/bin/env bash
app="$APP_DIR/main.py"
if [[ ! -f "\$app" ]]; then
  msg="VectorIA ya no está en $APP_DIR. Ejecuta ./install.sh desde su carpeta actual."
  echo "\$msg" >&2
  kdialog --error "\$msg" 2>/dev/null || zenity --error --text="\$msg" 2>/dev/null || notify-send "VectorIA" "\$msg" 2>/dev/null || true
  exit 1
fi
exec "$PYTHON_BIN" "\$app" "\$@"
EOF
chmod +x "$BIN/vectoria"

cat > "$APPS/vectoria.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=VectorIA
GenericName=Equipo de agentes de IA
Comment=Orquesta varios agentes de IA que trabajan como un equipo, en local
Exec=$BIN/vectoria
Icon=vectoria
Terminal=false
Categories=Development;
Keywords=ia;agentes;llm;orquestador;claude;gpt;gemini;deepseek;ollama;
StartupWMClass=vectoria
StartupNotify=true
EOF

update-desktop-database "$APPS" 2>/dev/null || true
gtk-update-icon-cache "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
kbuildsycoca6 2>/dev/null || true

echo "✔ VectorIA instalado. Búscalo en el menú de aplicaciones o ejecuta: vectoria"
echo "  Configuración: ~/.config/vectoria   Datos: ~/.local/share/vectoria   Logs: ~/.local/state/vectoria/logs"
if [[ ":$PATH:" != *":$BIN:"* ]]; then
  echo "  Aviso: añade $BIN a tu PATH para ejecutar 'vectoria' desde cualquier terminal."
fi
