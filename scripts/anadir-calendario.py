#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Añade «Calendario» al menú de todas las páginas del sitio y al pie.

El generador ya lo pone en las páginas que él escribe (entregas,
historial, avisos, gestión, calendario y listado); este script se
ocupa de las páginas estáticas, con el mismo formato que ya tienen.
No toca poloscreativos/ ni los plantilla.html.
"""
import os
import shutil

RAIZ = "/srv/actividad4eso"
MARCA_LISTADO = '<li><a href="/listado/">Listado</a></li>'
NUEVO_LISTADO = ('<li><a href="/calendario/">Calendario</a></li>\n'
                 '    ' + MARCA_LISTADO)
MARCA_AVISOS = '<li><a href="/avisos/">Avisos</a></li>'
NUEVO_AVISOS = (MARCA_AVISOS + '\n'
                '        <li><a href="/calendario/">Calendario de plazos</a></li>')


def paginas():
    for base, dirs, archivos in os.walk(RAIZ):
        dirs[:] = [d for d in dirs if d not in ("poloscreativos", "listado")]
        for a in sorted(archivos):
            if not a.endswith(".html") or a == "plantilla.html":
                continue
            yield os.path.join(base, a)


def main():
    tocadas, ya_estaban = [], []
    for ruta in paginas():
        with open(ruta, encoding="utf-8") as fh:
            texto = fh.read()
        nuevo = texto
        if MARCA_LISTADO in nuevo and NUEVO_LISTADO not in nuevo:
            nuevo = nuevo.replace(MARCA_LISTADO, NUEVO_LISTADO, 1)
        if MARCA_AVISOS in nuevo and NUEVO_AVISOS not in nuevo:
            nuevo = nuevo.replace(MARCA_AVISOS, NUEVO_AVISOS, 1)
        if nuevo == texto:
            if MARCA_LISTADO in texto or MARCA_AVISOS in texto:
                ya_estaban.append(os.path.relpath(ruta, RAIZ))
            continue
        bak = ruta + ".bak-20261211"
        if not os.path.exists(bak):
            shutil.copy2(ruta, bak)
        tmp = ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(nuevo)
        os.chmod(tmp, 0o644)
        os.replace(tmp, ruta)
        tocadas.append(os.path.relpath(ruta, RAIZ))

    print("menú con Calendario en %d páginas:" % len(tocadas))
    for t in tocadas:
        print("  " + t)
    print("sin cambios (ya lo tenían): %d" % len(ya_estaban))


if __name__ == "__main__":
    main()
