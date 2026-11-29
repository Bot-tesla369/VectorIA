"""Contenedores que mantienen el contenido accesible sin imponer tamaño a KWin."""
from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QScrollArea, QStackedWidget, QWidget


def scrollable(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setMinimumSize(0, 0)
    area.setWidget(content)
    return area


class ScrollStack(QStackedWidget):
    """Páginas desplazables conservando la API de navegación de QStackedWidget.

    Los mínimos de formularios y tablas quedan dentro del viewport. Una página
    grande u oculta no amplía la ventana ni invade los otros mosaicos.
    """

    def addWidget(self, page: QWidget) -> int:
        return super().addWidget(scrollable(page))

    def widget(self, index: int) -> QWidget | None:
        area = super().widget(index)
        return area.widget() if area is not None else None

    def currentWidget(self) -> QWidget | None:
        return self.widget(self.currentIndex())

    def indexOf(self, page: QWidget) -> int:
        return next((i for i in range(self.count()) if self.widget(i) is page), -1)

    def setCurrentWidget(self, page: QWidget) -> None:
        index = self.indexOf(page)
        if index >= 0:
            self.setCurrentIndex(index)
