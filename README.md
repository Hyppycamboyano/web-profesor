# web-profesor

Web del servidor de clase de 4º ESO (Raspberry Pi). Copia de `/srv/actividad4eso`
preparada para trabajar el código desde GitHub.

## Contenido

- Páginas estáticas: `index.html`, `css/`, `js/`, `img/`, `aplicaciones-informaticas/`,
  `comercio-electronico/`, `polos-creativos/`, `plantilla.html`, materiales de clase.
- `scripts/generar-entregas.py`: generador de las páginas dinámicas (entregas,
  historial, avisos, gestión, notas, calendario y listado). Es la fuente de verdad
  de esas secciones en la Raspberry (`/usr/local/bin/generar-entregas.py`).
- `scripts/copia-usb.py` y `scripts/anadir-calendario.py`: otros scripts del servidor.
- `gestion/`, `gestion/notas/`, `entregas.html`, `historial.html`, `listado/`:
  versiones **en blanco** (sin alumnos ni notas) generadas por el script para poder
  trabajar su código. En la Raspberry se regeneran cada minuto con los datos reales.

## Datos de alumnos:

Los datos reales (alumnos, notas, entregas, trabajos de alumnos) viven solo en la
Raspberry (`/srv/actividad4eso` y `/var/lib/actividad4eso`) y **no se suben al repo**.
No añadas nombres, correos ni notas reales a este repositorio.

Los datos de los alumnos están protegidos.