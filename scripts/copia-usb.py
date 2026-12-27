#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Copia de seguridad de la web a un USB enchufado a la Raspberry.

Cada hora (cron) comprueba si hay un disco enchufado en /dev/sd*,
lo monta si hace falta y copia con rsync:

    /srv/actividad4eso/  ->  <usb>/actividad4eso/web/
    /var/lib/actividad4eso/ -> <usb>/actividad4eso/datos/   (correos, CSV, diario)
    /etc/nginx/          ->  <usb>/actividad4eso/nginx/

El resultado queda en /var/lib/actividad4eso/form/copia.json, que es
lo que enseña la página de /gestion/.
"""
import datetime
import json
import os
import subprocess

MONTAJE = "/mnt/usb"
COPIA_JSON = "/var/lib/actividad4eso/form/copia.json"
LOG = "/var/log/copia-usb.log"
ORIGENES = [
    ("/srv/actividad4eso/", "web/"),
    ("/var/lib/actividad4eso/", "datos/"),
    ("/etc/nginx/", "nginx/"),
]


def log(texto):
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                                  texto))
    except Exception:
        pass


def guardar(cuando, estado, extra=""):
    dato = {"cuando": cuando, "estado": estado}
    if extra:
        dato["detalle"] = extra
    try:
        os.makedirs(os.path.dirname(COPIA_JSON), exist_ok=True)
        tmp = COPIA_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dato, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, COPIA_JSON)
    except Exception as e:
        log("no se pudo escribir copia.json: %s" % e)


def disco_enchufado():
    """Particiones de disco real (sda1, sdb1...), excluyendo la tarjeta."""
    try:
        salida = subprocess.check_output(
            ["lsblk", "-rno", "NAME,TYPE,FSTYPE,MOUNTPOINT"],
            universal_newlines=True)
    except Exception:
        return []
    particiones = []
    for linea in salida.splitlines():
        partes = linea.split()
        if len(partes) < 2 or partes[1] != "part":
            continue
        nombre = partes[0]
        if not nombre.startswith("sd"):
            continue
        particiones.append("/dev/" + nombre)
    return particiones


def montado_en(nombre):
    try:
        salida = subprocess.check_output(["findmnt", "-rno", "TARGET", nombre],
                                         universal_newlines=True).strip()
        return salida
    except Exception:
        return ""


def montar(nombre):
    os.makedirs(MONTAJE, exist_ok=True)
    if montado_en(nombre):
        return montado_en(nombre)
    for intento in ("auto", "vfat", "exfat", "ntfs3", "ext4"):
        r = subprocess.run(["mount", "-t", intento, nombre, MONTAJE],
                           capture_output=True, universal_newlines=True)
        if r.returncode == 0:
            log("montado %s (%s) en %s" % (nombre, intento, MONTAJE))
            return MONTAJE
    log("no se ha podido montar %s: %s" % (nombre, r.stderr.strip()))
    return ""


def rsync(origen, destino):
    os.makedirs(destino, exist_ok=True)
    r = subprocess.run(["rsync", "-a", "--delete", "--exclude", "*.bak-*",
                        origen + "/", destino + "/"],
                       capture_output=True, universal_newlines=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "rsync devolvió %d" % r.returncode)
    return True


def main():
    cuando = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    particiones = disco_enchufado()
    if not particiones:
        guardar(cuando, "sin-usb", "no hay ningún disco enchufado")
        log("sin disco enchufado")
        return
    destino_base = ""
    for p in particiones:
        destino_base = montar(p)
        if destino_base:
            break
    if not destino_base:
        guardar(cuando, "error", "disco enchufado pero no se pudo montar")
        return

    try:
        for origen, sub in ORIGENES:
            if os.path.isdir(origen):
                rsync(origen, os.path.join(destino_base, "actividad4eso", sub))
    except Exception as e:
        guardar(cuando, "error", str(e)[:200])
        log("ERROR al copiar: %s" % e)
        return

    log("copia hecha en %s" % destino_base)
    guardar(cuando, "ok", destino_base)


if __name__ == "__main__":
    main()
