"""Vista «APIs»: proveedores, claves (llavero), prueba de conexión, modelos, precios y presupuesto."""
from __future__ import annotations

import logging
from typing import Any, Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                             QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QScrollArea,
                             QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...providers import api_models
from ...platform_utils import keyring_hint
from ...providers.base import REGIONS, ModelInfo
from ...providers.pricing import format_total, unpriced_note
from ...providers.registry import ConfigError, ProviderConfig, ProviderRegistry
from ...security.redact import mask_key
from ...security.secrets import SecretStoreError
from ...store import Store
from .. import theme as T
from ..widgets.common import button, dot_pixmap, label
from ..worker import run_async

log = logging.getLogger("vectoria.ui.providers")

HELP = (
    f"**Claves:** se guardan solo en {keyring_hint()} y aquí se ven enmascaradas. "
    "**Región:** los proveedores **CN** procesan los datos en China; un proyecto *privado* nunca "
    "les envía contexto.")


def _region_badge(region: str) -> str:
    color = T.AMBER if region == "CN" else T.MUTED
    return f"<span style='color:{color}; font-weight:700'>{region}</span>"


class CustomProviderDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Proveedor personalizado")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        self.pid = QLineEdit()
        self.pid.setPlaceholderText("mi-proveedor")
        self.name = QLineEdit()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://…/v1  (compatible con OpenAI)")
        self.region = QComboBox()
        self.region.addItems([r for r in REGIONS if r != "LOCAL"])
        self.needs_key = QCheckBox("Necesita clave de API")
        self.needs_key.setChecked(True)
        form.addRow("Id", self.pid)
        form.addRow("Nombre", self.name)
        form.addRow("URL base", self.url)
        form.addRow("Región", self.region)
        form.addRow("", self.needs_key)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Añadir")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


class ProviderDetail(QWidget):
    """Panel de edición de un proveedor."""

    changed = pyqtSignal(str)
    use_everywhere = pyqtSignal(str, str)          # proveedor, modelo

    def __init__(self, registry: ProviderRegistry, store: Store, parent: QWidget | None = None):
        super().__init__(parent)
        self.registry = registry
        self.store = store
        self.cfg: ProviderConfig | None = None
        self.models: list[ModelInfo] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 0, 4, 20)
        lay.setSpacing(10)
        head = QHBoxLayout()
        self.title = label("", "H2")
        head.addWidget(self.title)
        self.region_lb = label("")
        self.region_lb.setTextFormat(Qt.TextFormat.RichText)
        head.addWidget(self.region_lb)
        head.addStretch()
        self.enabled = QCheckBox("Activado")
        head.addWidget(self.enabled)
        lay.addLayout(head)

        # --- clave
        key_card = self._card()
        kl = QFormLayout(key_card)
        kl.setContentsMargins(18, 14, 18, 14)
        self.key_status = label("", "Muted")
        kl.addRow("Clave", self.key_status)
        krow = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Pega aquí la clave nueva")
        krow.addWidget(self.key_edit, 1)
        self.key_save = button("Guardar clave", "Primary")
        self.key_save.clicked.connect(self.save_key)
        krow.addWidget(self.key_save)
        self.key_del = button("Borrar", "Danger")
        self.key_del.clicked.connect(self.delete_key)
        krow.addWidget(self.key_del)
        self.key_row = QWidget()
        self.key_row.setLayout(krow)
        krow.setContentsMargins(0, 0, 0, 0)
        kl.addRow("", self.key_row)
        trow = QHBoxLayout()
        self.test_btn = button("Probar conexión")
        self.test_btn.clicked.connect(self.test_connection)
        trow.addWidget(self.test_btn)
        self.test_result = label("", "Muted", wrap=True)
        trow.addWidget(self.test_result, 1)
        kl.addRow("", self._wrap(trow))
        lay.addWidget(key_card)

        # --- conexión y modelos
        conn = self._card()
        cl = QFormLayout(conn)
        cl.setContentsMargins(18, 14, 18, 14)
        self.base_url = QLineEdit()
        cl.addRow("URL base", self.base_url)
        self.region = QComboBox()
        self.region.addItems([r for r in REGIONS if r != "LOCAL"])
        cl.addRow("Región", self.region)
        mrow = QHBoxLayout()
        self.default_model = QComboBox()
        self.default_model.setEditable(True)
        self.default_model.setMinimumWidth(280)
        mrow.addWidget(self.default_model, 1)
        self.load_models = button("Cargar modelos", "Ghost")
        self.load_models.clicked.connect(self.fetch_models)
        mrow.addWidget(self.load_models)
        cl.addRow("Modelo por defecto", self._wrap(mrow))
        self.use_all = button("Usar este modelo en todos los agentes", "Primary",
                              tip="Cambia proveedor y modelo de todos tus agentes")
        self.use_all.clicked.connect(self._use_everywhere)
        cl.addRow("", self.use_all)
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 10_000)
        self.budget.setDecimals(2)
        self.budget.setPrefix("$ ")
        self.budget.setSpecialValueText("Sin límite")
        self.budget.setMinimumWidth(140)
        cl.addRow("Presupuesto diario", self.budget)
        self.spent = label("", "Dim")
        cl.addRow("", self.spent)
        lay.addWidget(conn)

        # --- precios
        price_card = self._card()
        pl = QVBoxLayout(price_card)
        pl.setContentsMargins(18, 14, 18, 14)
        ph = QHBoxLayout()
        ph.addWidget(label("Precios (USD por millón de tokens)", "H3"))
        ph.addStretch()
        add_row = button("Añadir fila", "Ghost")
        add_row.clicked.connect(lambda: self._add_price_row("", "", "", ""))
        ph.addWidget(add_row)
        del_row = button("Quitar fila", "Ghost")
        del_row.clicked.connect(self._remove_price_row)
        ph.addWidget(del_row)
        pl.addLayout(ph)
        self.prices = QTableWidget(0, 4)
        self.prices.setHorizontalHeaderLabels(["Modelo", "Entrada", "Salida", "Caché (lectura)"])
        self.prices.verticalHeader().setVisible(False)
        self.prices.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.prices.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.prices.setMinimumHeight(150)
        pl.addWidget(self.prices)
        pl.addWidget(label("Sin precio, el coste se muestra como «sin precio» (no se inventa). "
                           "Verifica los valores en la web de cada proveedor.", "Dim", wrap=True))
        lay.addWidget(price_card)

        brow = QHBoxLayout()
        self.remove_btn = button("Eliminar proveedor", "Danger")
        self.remove_btn.clicked.connect(self.remove_provider)
        brow.addWidget(self.remove_btn)
        brow.addStretch()
        self.save_msg = label("", "Dim")
        brow.addWidget(self.save_msg)
        save = button("Guardar cambios", "Primary")
        save.clicked.connect(self.save)
        brow.addWidget(save)
        lay.addLayout(brow)
        lay.addStretch()

    @staticmethod
    def _card() -> QFrame:
        f = QFrame()
        f.setObjectName("Card")
        return f

    @staticmethod
    def _wrap(layout: QHBoxLayout) -> QWidget:
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    # ---------------------------------------------------------------- carga
    def show_provider(self, pid: str) -> None:
        cfg = self.registry.get(pid)
        if cfg is None:
            return
        self.cfg = cfg
        self.models = []
        self.title.setText(cfg.name)
        self.region_lb.setText(_region_badge(cfg.region) + f" &nbsp;·&nbsp; <span style='color:{T.DIM}'>{cfg.id}</span>")
        self.enabled.setChecked(cfg.enabled)
        self.base_url.setText(cfg.base_url)
        self.base_url.setEnabled(cfg.type not in ("mock", "cli"))
        self.region.setCurrentText(cfg.region)
        self.default_model.clear()
        self.default_model.addItems(cfg.suggested_models)
        self.default_model.setCurrentText(cfg.default_model)
        self.budget.setValue(cfg.budget_daily_usd or 0)
        spent = self.store.cost_today(provider=cfg.id)
        missing = self.store.unpriced_today(provider=cfg.id)
        self.spent.setText(f"Gastado hoy: {format_total(spent, missing, 4)}"
                           + (f" ({unpriced_note(missing)})" if missing else ""))
        self.prices.setRowCount(0)
        for model, p in cfg.pricing.items():
            self._add_price_row(model, p.get("input", ""), p.get("output", ""),
                                p.get("cache_read", ""))
        self.test_result.setText("")
        self.save_msg.setText("")
        self.remove_btn.setVisible(not cfg.builtin)
        self._refresh_key()

    def _refresh_key(self) -> None:
        cfg = self.cfg
        if cfg is None:
            return
        self.key_row.setVisible(cfg.needs_key)
        self.key_edit.clear()
        if not cfg.needs_key:
            self.key_status.setText("Usa la sesión del CLI oficial. La conexión solo comprueba el ejecutable."
                                    if cfg.type == "cli" else "No necesita clave.")
            return
        ok, msg = self.registry.secrets.available()
        if not ok:
            self.key_status.setText(f"⚠ Llavero no disponible ({msg}). No se guardarán claves.")
            self.key_save.setEnabled(False)
            self.key_del.setEnabled(False)
            return
        key = self.registry.secrets.get(cfg.id)
        self.key_status.setText(f"✓ Guardada en el llavero: {mask_key(key)}" if key
                                else "Sin clave.")
        self.key_save.setEnabled(True)
        self.key_del.setEnabled(bool(key))

    def _add_price_row(self, model: str, inp: Any, out: Any, cache: Any) -> None:
        r = self.prices.rowCount()
        self.prices.insertRow(r)
        for c, v in enumerate((model, inp, out, cache)):
            self.prices.setItem(r, c, QTableWidgetItem("" if v is None else str(v)))

    def _remove_price_row(self) -> None:
        rows = sorted({i.row() for i in self.prices.selectedIndexes()}, reverse=True)
        for r in rows:
            self.prices.removeRow(r)

    # ---------------------------------------------------------------- acciones
    def save_key(self) -> None:
        if self.cfg is None:
            return
        key = self.key_edit.text().strip()
        self.key_edit.clear()
        if not key:
            return
        try:
            self.registry.secrets.set(self.cfg.id, key)
        except SecretStoreError as e:
            QMessageBox.warning(self, "Clave", str(e))
            return
        self.store.audit("usuario", "secret.set", self.cfg.id, "ok")
        self._refresh_key()
        self.changed.emit(self.cfg.id)

    def delete_key(self) -> None:
        if self.cfg is None:
            return
        if QMessageBox.question(self, "Borrar clave",
                                f"¿Borrar la clave de «{self.cfg.name}» del llavero?") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            self.registry.secrets.delete(self.cfg.id)
        except SecretStoreError as e:
            QMessageBox.warning(self, "Clave", str(e))
            return
        self.store.audit("usuario", "secret.delete", self.cfg.id, "ok")
        self._refresh_key()
        self.changed.emit(self.cfg.id)

    def _collect(self) -> dict[str, Any]:
        assert self.cfg is not None
        raw = self.cfg.to_dict()
        raw["enabled"] = self.enabled.isChecked()
        raw["base_url"] = self.base_url.text().strip()
        raw["region"] = self.region.currentText()
        raw["default_model"] = self.default_model.currentText().strip()
        raw["budget_daily_usd"] = self.budget.value() or None
        pricing: dict[str, dict[str, float]] = {}
        for r in range(self.prices.rowCount()):
            vals = [(self.prices.item(r, c).text().strip() if self.prices.item(r, c) else "")
                    for c in range(4)]
            if not vals[0]:
                continue
            try:
                entry = {"input": float(vals[1].replace(",", ".")),
                         "output": float(vals[2].replace(",", "."))}
                if vals[3]:
                    entry["cache_read"] = float(vals[3].replace(",", "."))
            except ValueError:
                raise ConfigError(f"Precio inválido en la fila de «{vals[0]}».") from None
            pricing[vals[0]] = entry
        raw["pricing"] = pricing
        return raw

    def save(self) -> None:
        if self.cfg is None:
            return
        try:
            raw = self._collect()
            cfg = self.registry.update(self.cfg.id, raw)
        except ConfigError as e:
            QMessageBox.warning(self, "No se puede guardar", str(e))
            return
        self.store.audit("usuario", "provider.update", cfg.id, "ok",
                         {"region": cfg.region, "enabled": cfg.enabled})
        self.save_msg.setText("✓ Guardado")
        self.show_provider(cfg.id)
        self.save_msg.setText("✓ Guardado")
        self.changed.emit(cfg.id)

    def _provider_for_test(self) -> Callable[[], Any] | None:
        """Guarda primero los cambios de URL/región para probar lo que se ve."""
        if self.cfg is None:
            return None
        try:
            raw = self._collect()
            if raw["base_url"] != self.cfg.base_url or raw["region"] != self.cfg.region:
                self.registry.update(self.cfg.id, raw)
            provider = self.registry.create(self.cfg.id)
        except ConfigError as e:
            self.test_result.setText(f"✗ {e}")
            return None
        return provider

    def test_connection(self) -> None:
        provider = self._provider_for_test()
        if provider is None:
            return
        pid = self.cfg.id if self.cfg else ""
        self.test_btn.setEnabled(False)
        self.test_result.setText("Probando…")

        def done(res: tuple[bool, str]) -> None:
            self.test_btn.setEnabled(True)
            ok, msg = res
            self.test_result.setText(("✓ " if ok else "✗ ") + msg)
            self.store.audit("usuario", "provider.test", pid, "ok" if ok else "error")
            self.changed.emit(pid)

        def fail(e: Exception) -> None:
            self.test_btn.setEnabled(True)
            self.test_result.setText(f"✗ {e}")

        run_async(provider.test_connection, done, fail)

    def _use_everywhere(self) -> None:
        if self.cfg is None:
            return
        model = self.default_model.currentText().strip()
        if not model:
            self.test_result.setText("✗ Elige o escribe un modelo primero (Cargar modelos).")
            return
        self.save()                     # URL y modelo elegidos quedan guardados
        self.use_everywhere.emit(self.cfg.id, model)

    def fetch_models(self) -> None:
        provider = self._provider_for_test()
        if provider is None:
            return
        self.load_models.setEnabled(False)
        current = self.default_model.currentText()
        pid = self.cfg.id if self.cfg else ""

        def done(models: list[ModelInfo]) -> None:
            self.load_models.setEnabled(True)
            self.models = models
            api_models.remember(pid, [m.id for m in models])
            self.default_model.clear()
            self.default_model.addItems([m.id for m in models])
            self.default_model.setCurrentText(current)
            # Rellenar precios conocidos del listado sin pisar los existentes.
            have = {self.prices.item(r, 0).text() for r in range(self.prices.rowCount())
                    if self.prices.item(r, 0)}
            added = 0
            for m in models:
                if m.input_price is not None and m.output_price is not None and m.id == current \
                        and m.id not in have:
                    self._add_price_row(m.id, round(m.input_price, 4), round(m.output_price, 4), "")
                    added += 1
            self.test_result.setText(f"✓ {len(models)} modelos cargados"
                                     + (" · precio añadido desde el listado" if added else ""))

        def fail(e: Exception) -> None:
            self.load_models.setEnabled(True)
            self.test_result.setText(f"✗ {e}")

        run_async(provider.list_models, done, fail)

    def remove_provider(self) -> None:
        if self.cfg is None or self.cfg.builtin:
            return
        if QMessageBox.question(self, "Eliminar", f"¿Eliminar «{self.cfg.name}»?") \
                != QMessageBox.StandardButton.Yes:
            return
        pid = self.cfg.id
        try:
            self.registry.secrets.delete(pid)
        except SecretStoreError:
            pass
        self.registry.remove(pid)
        self.store.audit("usuario", "provider.remove", pid, "ok")
        self.cfg = None
        self.changed.emit("")


class ProvidersView(QWidget):
    providers_changed = pyqtSignal()
    use_everywhere = pyqtSignal(str, str)

    def __init__(self, registry: ProviderRegistry, store: Store, parent: QWidget | None = None):
        super().__init__(parent)
        self.registry = registry
        self.store = store
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 28, 32, 0)
        lay.setSpacing(6)
        lay.addWidget(label("APIs", "H1"))
        help_lb = label(HELP, "Muted", wrap=True)
        help_lb.setTextFormat(Qt.TextFormat.MarkdownText)
        lay.addWidget(help_lb)
        self.banner = label("", "Accent", wrap=True)
        lay.addWidget(self.banner)
        lay.addSpacing(10)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 12)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.list, 1)
        add = button("＋ Proveedor personalizado", "Ghost")
        add.clicked.connect(self.add_custom)
        ll.addWidget(add)
        left.setMinimumWidth(240)
        left.setMaximumWidth(320)
        split.addWidget(left)

        self.detail = ProviderDetail(registry, store)
        self.detail.changed.connect(self._on_changed)
        self.detail.use_everywhere.connect(self.use_everywhere)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.detail)
        split.addWidget(scroll)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)
        self._loaded = False

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._loaded:
            self.refresh()

    def refresh(self, select: str | None = None) -> None:
        ok, msg = self.registry.secrets.available()
        warnings = []
        if not ok:
            warnings.append(f"⚠ No hay un llavero seguro disponible ({msg}). Las claves no se "
                            f"guardarán hasta que {keyring_hint()} esté activo.")
        warnings += [f"⚠ providers.yaml: {e}" for e in self.registry.errors]
        self.banner.setText("\n".join(warnings))
        self.banner.setVisible(bool(warnings))
        current = select or (self.list.currentItem().data(Qt.ItemDataRole.UserRole)
                             if self.list.currentItem() else None)
        self.list.blockSignals(True)
        self.list.clear()
        for cfg in self.registry.selectable():
            has = self.registry.has_key(cfg.id)
            color = (T.DIM if not cfg.enabled else (T.ACCENT if has else T.BORDER2))
            item = QListWidgetItem(f"{cfg.name}   {cfg.region}")
            item.setIcon(QIcon(dot_pixmap(color, 10)))
            tip = "Desactivado" if not cfg.enabled else ("Listo" if has else "Falta la clave")
            if cfg.region == "CN":
                item.setForeground(QColor(T.AMBER if cfg.enabled else T.DIM))
                tip += " · Región CN"
            item.setToolTip(tip)
            item.setData(Qt.ItemDataRole.UserRole, cfg.id)
            self.list.addItem(item)
            if cfg.id == current:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        item = self.list.currentItem()
        if item:
            self.detail.show_provider(item.data(Qt.ItemDataRole.UserRole))
        self._loaded = True

    def _on_select(self, item: QListWidgetItem | None, _prev: Any) -> None:
        if item:
            self.detail.show_provider(item.data(Qt.ItemDataRole.UserRole))

    def _on_changed(self, pid: str) -> None:
        self.refresh(select=pid or None)
        self.providers_changed.emit()

    def add_custom(self) -> None:
        dlg = CustomProviderDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            cfg = self.registry.add_custom(dlg.pid.text().strip(), dlg.name.text().strip(),
                                           dlg.url.text().strip(), dlg.region.currentText(),
                                           dlg.needs_key.isChecked())
        except ConfigError as e:
            QMessageBox.warning(self, "Proveedor personalizado", str(e))
            return
        self.store.audit("usuario", "provider.add", cfg.id, "ok", {"region": cfg.region})
        self._on_changed(cfg.id)
