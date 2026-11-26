#!/usr/bin/env bash
# Instala VectorIA en el menú de aplicaciones de KDE (solo para tu usuario).
# No descarga nada ni instala paquetes: usa el Python y PyQt6 del sistema.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"

if [[ "${1:-}" == "--uninstall" ]]; then
  rm -f "$APPS/vectoria.desktop" "$ICONS/vectoria.svg" "$BIN/vectoria"
  update-desktop-database "$APPS" 2>/dev/null || true
  kbuildsycoca6 2>/dev/null || true
  echo "✔ Lanzador de VectorIA eliminado. Tus datos siguen en ~/.local/share/vectoria y ~/.config/vectoria."
  exit 0
fi

missing=()
for mod in PyQt6 httpx keyring yaml; do
  python3 -c "import $mod" 2>/dev/null || missing+=("$mod")
done
if (( ${#missing[@]} )); then
  echo "Faltan módulos de Python: ${missing[*]}"
  echo "Instálalos con:  sudo dnf install python3-pyqt6 python3-httpx python3-keyring python3-pyyaml"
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
  kdialog --error "\$msg" 2>/dev/null || notify-send "VectorIA" "\$msg" 2>/dev/null
  exit 1
fi
exec python3 "\$app" "\$@"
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
kbuildsycoca6 2>/dev/null || true

echo "✔ VectorIA instalado. Búscalo en el menú de aplicaciones o ejecuta: vectoria"
echo "  Configuración: ~/.config/vectoria   Datos: ~/.local/share/vectoria   Logs: ~/.local/state/vectoria/logs"
