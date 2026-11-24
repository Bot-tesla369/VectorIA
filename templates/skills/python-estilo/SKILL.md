---
name: python-estilo
description: Convenciones de estilo para código Python del usuario (tipos, nombres, comentarios en español, tests con unittest).
---

# Estilo Python

- Python 3.12+ con anotaciones de tipo en funciones públicas.
- Identificadores en inglés; comentarios y docstrings en español.
- Funciones cortas; preferir `dataclasses` a diccionarios sueltos.
- `pathlib` para rutas; nunca concatenar cadenas para construir rutas.
- Errores: excepciones específicas, nunca `except:` desnudo.
- Tests con `unittest`, uno por comportamiento, sin red ni datos reales.
