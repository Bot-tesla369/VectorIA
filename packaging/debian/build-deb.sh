#!/usr/bin/env bash
# Construye un paquete .deb (Architecture: all) para Debian y Ubuntu.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="$(python3 -c "import sys; sys.path.insert(0, '$ROOT'); import vectoria; print(vectoria.__version__)")"
OUT_DIR="$ROOT/dist"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "Falta dpkg-deb (instala dpkg en Debian/Ubuntu)." >&2
  exit 1
fi

PKG_ROOT="$STAGE/vectoria_${VERSION}_all"
mkdir -p "$PKG_ROOT/DEBIAN" \
         "$PKG_ROOT/usr/share/vectoria" \
         "$PKG_ROOT/usr/bin" \
         "$PKG_ROOT/usr/share/applications" \
         "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps"

cp -r "$ROOT/vectoria" "$ROOT/templates" "$ROOT/assets" "$ROOT/sandbox" "$ROOT/main.py" "$PKG_ROOT/usr/share/vectoria/"
find "$PKG_ROOT/usr/share/vectoria" -type d -name "__pycache__" -exec rm -rf {} +

cat > "$PKG_ROOT/usr/bin/vectoria" <<'EOF'
#!/usr/bin/env bash
exec python3 /usr/share/vectoria/main.py "$@"
EOF
chmod 755 "$PKG_ROOT/usr/bin/vectoria"

cp "$ROOT/assets/vectoria.svg" "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps/vectoria.svg"

cat > "$PKG_ROOT/usr/share/applications/vectoria.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=VectorIA
GenericName=Equipo de agentes de IA
Comment=Orquesta varios agentes de IA que trabajan como un equipo, en local
Exec=/usr/bin/vectoria
Icon=vectoria
Terminal=false
Categories=Development;
Keywords=ia;agentes;llm;orquestador;claude;gpt;gemini;deepseek;
StartupWMClass=vectoria
StartupNotify=true
EOF

cat > "$PKG_ROOT/DEBIAN/control" <<EOF
Package: vectoria
Version: $VERSION
Section: devel
Priority: optional
Architecture: all
Depends: python3 (>= 3.11), python3-pyqt6, python3-httpx, python3-keyring, python3-yaml
Recommends: git, podman, kitty, gnome-keyring | kwalletmanager
Maintainer: Daniel Romero <https://github.com/Bot-tesla369/VectorIA>
Description: Plataforma local de orquestacion multiagente
 Orquesta varios agentes de IA (API y CLI) que trabajan como un equipo,
 con proyectos en worktrees git, sandbox Podman, MCP y plugins declarativos.
EOF

mkdir -p "$OUT_DIR"
dpkg-deb --build "$PKG_ROOT" "$OUT_DIR/vectoria_${VERSION}_all.deb"
echo "✔ Paquete creado: $OUT_DIR/vectoria_${VERSION}_all.deb"
