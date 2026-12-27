#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera /srv/actividad4eso/entregas.html
Tabla automática con el estado de las carpetas de los alumnos.

Se ejecuta desde cron cada 5 minutos:
    */5 * * * * /usr/bin/python3 /usr/local/bin/generar-entregas.py

Además lleva un REGISTRO DE ENTREGAS en HISTORIAL: en cada ejecución
compara los archivos de las carpetas de alumnos con los que había la
vez anterior y apunta una línea por cada subida o modificación. Así la
tabla puede mostrar TODAS las horas de entrega de cada alumno, no sólo
la última. La fecha de cada evento es la del archivo (mtime), que es la
hora en que se subió al servidor.
"""

import base64
import datetime
import html
import imaplib
import json
import os
import pwd
import re
import shutil
import smtplib
import time
import urllib.parse
from email import message_from_bytes
from email.encoders import encode_base64
from email.header import decode_header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr, parsedate_to_datetime

RAIZ = "/srv/actividad4eso"
SALIDA = os.path.join(RAIZ, "entregas.html")
SALIDA_HIST = os.path.join(RAIZ, "historial.html")

# Registro de subidas (FUERA de la web: no se publica)
HISTORIAL = "/var/lib/actividad4eso/historial.json"
MAX_EVENTOS = 4000          # tope para que el JSON no crezca sin límite

# ---------------------------------------------------------------------
# Avisos y correo del profesor (todo lo sensible, fuera de la web)
# ---------------------------------------------------------------------
AVISOS_TXT = os.path.join(RAIZ, "avisos", "avisos.txt")   # fuente de verdad
PAGINA_AVISOS = os.path.join(RAIZ, "avisos", "index.html")
PAGINA_GESTION = os.path.join(RAIZ, "gestion", "index.html")
PORTADA = os.path.join(RAIZ, "index.html")

FORM = "/var/lib/actividad4eso/form"
SMTP_JSON = os.path.join(FORM, "smtp.json")
CLAVE_JSON = os.path.join(FORM, "clave.json")
ALUMNOS_CSV = os.path.join(FORM, "alumnos.csv")
FAMILIAS_CSV = os.path.join(FORM, "familias.csv")
# Notas: un .json por clase (lo escribe el navegador con el token) y una
# página por clase dentro de /gestion/notas/ (la escribe este script)
NOTAS_DIR = os.path.join(FORM, "notas")
NOTAS_SALIDA = os.path.join(RAIZ, "gestion", "notas")
NOTAS_SEMBRADO = os.path.join(NOTAS_DIR, ".sembrado")
COLA = os.path.join(FORM, "cola")
ENVIADOS = os.path.join(FORM, "enviados")
RESULTADO = os.path.join(FORM, "resultado.json")
LOG_CORREO = "/var/log/avisos-correo.log"
TOKEN_CONF = "/etc/nginx/conf.d/aviso-token.conf"
MAX_ENVIOS_GUARDADOS = 20   # resultados que se recuerdan en resultado.json
MAX_ENVIOS_HIST = 100       # correos ya enviados que se guardan en disco
INTENTOS_MAX = 3            # reintentos si no se conecta con el servidor SMTP
MAX_ADJ_N = 5               # archivos que se pueden adjuntar a un correo
MAX_ADJ_BYTES = 20 * 1024 * 1024  # y sin pasar de 20 MB en total (sin comprimir);
                                  # el SMTP del colegio acepta mensajes de 50 MB
                                  # y en base64 20 MB son ~27 MB de mensaje

# Buzón de correo recibido (IMAP, sólo lectura): lo lee la pestaña
# «Correo recibido» de la gestión. Nada de esto se instala: imaplib
# viene con Python, igual que smtplib.
BUZON_JSON = os.path.join(FORM, "buzon.json")
BUZON_HORA = os.path.join(FORM, "buzon.hora")
BUZON_MAX = 25              # correos recientes que se guardan para ver
BUZON_TTL = 180             # segundos mínimos entre comprobaciones
BUZON_CUERPO = 4000         # caracteres del cuerpo que se guardan
BUZON_TAM_MAX = 2 * 1024 * 1024   # no se descarga el texto de correos más grandes

# Calendario de plazos y diario de clase del profesor (fuera de la web)
PAGINA_CALENDARIO = os.path.join(RAIZ, "calendario", "index.html")
PAGINA_LISTADO = os.path.join(RAIZ, "listado", "index.html")
CALENDARIO_JSON = os.path.join(FORM, "calendario.json")
DIARIO_JSON = os.path.join(FORM, "diario.json")
COPIA_JSON = os.path.join(FORM, "copia.json")

# Horario individual del profesor (hoja "HORARIO INDIVIDUAL", rev. 1 sep 2026).
# Clave = día de la semana con lunes = 0; cada clase es
# (mañana/tarde, número de periodo, asignatura y grupo).
HORARIO = {
    0: [("mañana", 1, "Informática 1º GMAC"),
        ("mañana", 2, "SAC 2º GMAC"),
        ("mañana", 3, "Almacenaje 1º GB SSCC"),
        ("mañana", 4, "Economía 1º Bachillerato"),
        ("mañana", 5, "Almacenaje 1º GB SSCC"),
        ("mañana", 6, "Dixitalización 2º GMAC"),
        ("tarde", 2, "Almacenaje 1º GB SSCC")],
    1: [("mañana", 1, "SAC 2º GMAC"),
        ("mañana", 2, "Comercio electrónico 2º GMAC"),
        ("mañana", 3, "Electricidad 2º GB MV"),
        ("mañana", 4, "Comercio electrónico 2º GMAC"),
        ("mañana", 5, "Almacenaje 1º GB SSCC")],
    2: [("mañana", 1, "Atención al Cliente 2º GB SSCC"),
        ("mañana", 3, "Comercio electrónico 2º GMAC"),
        ("mañana", 4, "Dixitalización 2º GM Electrom"),
        ("mañana", 5, "Fluidos 1º GM Electrom")],
    3: [("mañana", 1, "Atención al Cliente 2º GB SSCC"),
        ("mañana", 3, "Atención al Cliente 2º GB SSCC"),
        ("mañana", 4, "SAC 2º GMAC"),
        ("mañana", 6, "Almacenaje 1º GB SSCC"),
        ("tarde", 1, "Informática 1º GMAC"),
        ("tarde", 2, "Informática 1º GMAC")],
    4: [("mañana", 2, "Economía 1º Bachillerato"),
        ("mañana", 3, "Informática 1º GMAC"),
        ("mañana", 4, "SAC 2º GMAC"),
        ("mañana", 5, "Economía 1º Bachillerato")],
}

# Marcas impresas en los calendarios oficiales del centro (las 4 hojas:
# 1º y 2º Grao Básico, 1º y 2º Grao Medio).
# Cada marca es (tipo, desde, hasta, detalle, cursos).
MARCAS = [
    # ---- festivos (igual en las 4 hojas) ----
    ("festivo", "2026-09-09", "2026-09-09", "Inicio de curso", "todos los cursos"),
    ("festivo", "2026-10-12", "2026-10-12", "Festa Nacional", "todos los cursos"),
    ("festivo", "2026-11-01", "2026-11-01", "Todos os Santos", "todos los cursos"),
    ("festivo", "2026-12-06", "2026-12-06", "Día da Constitución", "todos los cursos"),
    ("festivo", "2026-12-07", "2026-12-07", "Día do Ensino", "todos los cursos"),
    ("festivo", "2026-12-08", "2026-12-08", "Inmaculada Concepción", "todos los cursos"),
    ("festivo", "2026-12-22", "2027-01-07", "Nadal", "todos los cursos"),
    ("festivo", "2027-02-08", "2027-02-10", "Entroido", "todos los cursos"),
    ("festivo", "2027-03-19", "2027-03-19", "San Xosé", "todos los cursos"),
    ("festivo", "2027-03-22", "2027-03-29", "Semana Santa", "todos los cursos"),
    ("festivo", "2027-04-05", "2027-04-05", "Festividade local de Redondela", "todos los cursos"),
    ("festivo", "2027-05-01", "2027-05-01", "Festa do Traballo", "todos los cursos"),
    ("festivo", "2027-05-17", "2027-05-17", "Día das Letras Galegas", "todos los cursos"),
    ("festivo", "2027-05-27", "2027-05-27", "Corpus (festividade local de Redondela)", "todos los cursos"),
    # ---- evaluaciones ----
    ("evaluacion", "2026-11-09", "2026-11-13", "1ª Evaluación", "2º GB, 2º GM"),
    ("evaluacion", "2026-12-09", "2026-12-11", "1ª Evaluación", "1º GB, 1º GM"),
    ("evaluacion", "2026-12-14", "2026-12-15", "1ª Evaluación", "1º GB, 1º GM"),
    ("evaluacion", "2027-02-11", "2027-02-12", "2ª Evaluación intermedia", "2º GM"),
    ("evaluacion", "2027-02-15", "2027-02-17", "2ª Evaluación intermedia", "2º GM"),
    ("evaluacion", "2027-02-19", "2027-02-19", "2ª Evaluación", "2º GM"),
    ("evaluacion", "2027-02-22", "2027-02-24", "2ª Evaluación", "2º GM"),
    ("evaluacion", "2027-03-01", "2027-03-05", "2ª Evaluación intermedia", "2º GB"),
    ("evaluacion", "2027-03-10", "2027-03-12", "2ª Evaluación", "1º GB, 1º GM"),
    ("evaluacion", "2027-03-11", "2027-03-12", "2ª Evaluación", "2º GB"),
    ("evaluacion", "2027-03-15", "2027-03-16", "2ª Evaluación", "1º GB, 1º GM, 2º GB"),
    ("evaluacion", "2027-05-25", "2027-05-26", "3ª Evaluación", "1º GB"),
    ("evaluacion", "2027-05-28", "2027-05-28", "3ª Evaluación", "1º GB"),
    ("evaluacion", "2027-05-31", "2027-06-01", "3ª Evaluación", "1º GB"),
    ("evaluacion", "2027-06-02", "2027-06-04", "3ª Evaluación", "1º GM"),
    ("evaluacion", "2027-06-04", "2027-06-04", "Final ordinaria", "1º GB"),
    ("evaluacion", "2027-06-07", "2027-06-08", "3ª Evaluación", "1º GM"),
    ("evaluacion", "2027-06-07", "2027-06-10", "Final ordinaria", "1º GB"),
    ("evaluacion", "2027-06-11", "2027-06-11", "Final", "2º GB, 2º GM"),
    ("evaluacion", "2027-06-14", "2027-06-14", "Final", "2º GB, 2º GM"),
    ("evaluacion", "2027-06-14", "2027-06-16", "Final extraordinaria", "1º GB"),
    ("evaluacion", "2027-06-14", "2027-06-17", "Final", "1º GM"),
    # ---- juntas de evaluación ----
    ("junta", "2026-11-18", "2026-11-18", "Junta de evaluación", "2º GB, 2º GM"),
    ("junta", "2026-12-16", "2026-12-16", "Junta de evaluación", "1º GB, 1º GM"),
    ("junta", "2027-02-17", "2027-02-17", "Junta de evaluación", "2º GM"),
    ("junta", "2027-02-24", "2027-02-24", "Junta de evaluación", "2º GM"),
    ("junta", "2027-03-09", "2027-03-09", "Junta de evaluación", "2º GB"),
    ("junta", "2027-03-17", "2027-03-17", "Junta de evaluación", "1º GB, 1º GM, 2º GB"),
    ("junta", "2027-06-02", "2027-06-02", "Junta de evaluación", "1º GB"),
    ("junta", "2027-06-09", "2027-06-09", "Junta de evaluación", "1º GM"),
    ("junta", "2027-06-10", "2027-06-10", "Junta de evaluación", "1º GB"),
    ("junta", "2027-06-15", "2027-06-15", "Junta de evaluación", "2º GB, 2º GM"),
    ("junta", "2027-06-22", "2027-06-22", "Junta de evaluación", "1º GB, 1º GM"),
    # ---- notas ----
    ("notas", "2026-11-19", "2026-11-19", "Notas", "2º GB, 2º GM"),
    ("notas", "2026-12-21", "2026-12-21", "Notas", "1º GB, 1º GM"),
    ("notas", "2027-02-18", "2027-02-18", "Notas", "2º GM"),
    ("notas", "2027-02-25", "2027-02-25", "Notas", "2º GM"),
    ("notas", "2027-03-10", "2027-03-10", "Notas", "2º GB"),
    ("notas", "2027-03-18", "2027-03-18", "Notas", "1º GB, 1º GM, 2º GB"),
    ("notas", "2027-06-03", "2027-06-03", "Notas", "1º GB"),
    ("notas", "2027-06-09", "2027-06-09", "Notas", "1º GM"),
    ("notas", "2027-06-11", "2027-06-11", "Notas", "1º GB"),
    ("notas", "2027-06-16", "2027-06-16", "Notas", "2º GB, 2º GM"),
    ("notas", "2027-06-23", "2027-06-23", "Notas", "1º GB, 1º GM"),
    # ---- resto de marcas de las hojas ----
    ("pendientes", "2027-01-25", "2027-01-29", "Pendientes de 1º CM", "2º GB, 2º GM"),
    ("fct", "2027-03-02", "2027-06-04", "FCT", "2º GM"),
    ("fct", "2027-03-22", "2027-06-07", "FCT", "2º GB"),
    ("festas", "2027-06-17", "2027-06-21", "Festas escolares", "todos los cursos"),
    ("graduacion", "2027-06-10", "2027-06-10", "Acto de Graduación e orlas", "2º GB, 2º GM"),
    ("proyecto", "2027-03-17", "2027-03-17", "Límite para presentar el Proxecto Intermodal", "2º GB"),
    ("proyecto", "2027-06-07", "2027-06-11", "Clase obligatoria (Proxecto Intermodal / módulos pendentes)", "2º GB"),
    ("proyecto", "2027-06-07", "2027-06-15", "Clase obligatoria (Proxecto Intermodal)", "2º GM"),
]

TIPOS_EVENTO = ("entrega", "examen", "clase", "otro")
NOMBRE_TIPO = {"entrega": "Entrega", "examen": "Examen",
               "clase": "Clase", "otro": "Importante"}

# (título de la tabla, carpeta relativa a la raíz)
GRUPOS = [
    ("Publicaciones &mdash; Comercio electr&oacute;nico", "publicaciones"),
    ("Polos creativos &mdash; actividad del servidor", "poloscreativos"),
    ("Aplicaciones inform&aacute;ticas", "aplicaciones-informaticas"),
]

# Carpetas de la raíz que NO son de alumnos
EXCLUIR = {
    "comercio-electronico", "polos-creativos", "poloscreativos",
    "publicaciones", ".local",
}
PREFIJO_RAIZ = "4ESO_"      # carpetas que los alumnos crean en la raíz (LEEME)


def limpiar(t):
    """Repara nombres con codificación roja (surrogatos de surrogateescape)."""
    t = str(t)
    try:
        t.encode("utf-8")
        return t
    except UnicodeEncodeError:
        return t.encode("utf-8", "surrogateescape").decode("latin-1")


def esc(t):
    return html.escape(limpiar(t), quote=True)


# ---------------------------------------------------------------------
# Escritura sin gastar la tarjeta: el fichero sólo se toca si cambia algo
# ---------------------------------------------------------------------
RE_SEGUNDO = re.compile(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}")


def clave_contenido(texto):
    """Quita las marcas de «generada el ...» para poder comparar páginas."""
    return RE_SEGUNDO.sub("TS", texto)


def escribir_si_cambia(ruta, contenido, dueno="grovio"):
    """Escribe `contenido` en `ruta` sólo si no es ya lo que hay ahí.

    Las páginas llevan dentro la hora de generación, así que para comparar
    se ignoran las marcas de fecha con segundos: si sólo cambia la hora,
    el fichero no se toca (y entonces conserva la fecha de la última
    modificación de verdad). Devuelve True si ha escrito.
    """
    viejo = None
    try:
        with open(ruta, encoding="utf-8") as fh:
            viejo = fh.read()
    except Exception:
        viejo = None
    if viejo is not None and clave_contenido(viejo) == clave_contenido(contenido):
        return False
    tmp = ruta + ".tmp"
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(contenido)
    os.chmod(tmp, 0o644)
    os.replace(tmp, ruta)
    if dueno:
        try:
            u = pwd.getpwnam(dueno)
            os.chown(ruta, u.pw_uid, u.pw_gid)
        except Exception:
            pass
    return True


# ---------------------------------------------------------------------
# Avisos: lectura de avisos.txt y páginas que salen de él
# ---------------------------------------------------------------------
RE_AVISO = re.compile(r"^### \[(\d{2}/\d{2}/\d{4} \d{2}:\d{2})\][ \t]*(.*)$", re.M)
RE_URL = re.compile(r"(https?://[^\s<>\"']+)")


def leer_avisos():
    """Bloques de avisos.txt -> [{fecha, titulo, cuerpo, t}], del más
    antiguo al más reciente. Si el fichero no existe, no hay avisos."""
    try:
        with open(AVISOS_TXT, encoding="utf-8") as fh:
            texto = fh.read()
    except Exception:
        return []
    marcas = list(RE_AVISO.finditer(texto))
    out = []
    for i, m in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)
        reg = {"fecha": m.group(1), "titulo": m.group(2).strip(),
               "cuerpo": texto[m.end():fin].strip("\n")}
        try:
            reg["t"] = datetime.datetime.strptime(reg["fecha"],
                                                  "%d/%m/%Y %H:%M").timestamp()
        except Exception:
            reg["t"] = 0.0
        out.append(reg)
    out.sort(key=lambda a: a["t"])
    return out


def agrupar_avisos(avisos, margen=30 * 60):
    """Si se guarda la misma nota dos veces seguidas con menos de 30 minutos
    (una corrección), sólo se enseña la última: la misma regla que usa la
    tabla de entregas para juntar subidas."""
    fuera = []
    for a in avisos:
        if fuera and (fuera[-1]["titulo"] == a["titulo"] and
                      fuera[-1]["cuerpo"] == a["cuerpo"]):
            if a["t"] - fuera[-1]["t"] <= margen:
                fuera[-1] = a
                continue
        fuera.append(dict(a))
    return fuera


def cuerpo_html(texto):
    """Cuerpo del aviso en párrafos, escapado y con los enlaces clicables."""
    parrafos = []
    for p in texto.split("\n\n"):
        p = esc(p.strip()).replace("\n", "<br>\n")
        if not p:
            continue
        p = RE_URL.sub(lambda m: '<a href="%s">%s</a>' % (m.group(1), m.group(1)), p)
        parrafos.append("    <p style=\"margin:6px 0 0\">%s</p>" % p)
    return "\n".join(parrafos) or '    <p style="margin:6px 0 0">&nbsp;</p>'


def cuerpo_linea(texto, tope=260):
    """Cuerpo en una sola línea (para el banner de la portada)."""
    t = re.sub(r"\s+", " ", esc(texto)).strip()
    if len(t) > tope:
        t = t[:tope].rsplit(" ", 1)[0] + " &hellip;"
    return t


def leer_token():
    """El token de guardado, leído de la configuración de nginx (fuente única)."""
    try:
        with open(TOKEN_CONF, encoding="utf-8") as fh:
            m = re.search(r"\b[a-f0-9]{32}\b", fh.read())
            if m:
                return m.group(0)
    except Exception:
        pass
    return ""


def actualizar_portada(avisos):
    """Pone (o quita) el aviso destacado entre los marcadores de la portada.
    Devuelve True si ha escrito."""
    try:
        with open(PORTADA, encoding="utf-8") as fh:
            t = fh.read()
    except Exception:
        return False
    if "<!--AVISO-INICIO-->" not in t:
        return False
    contenido = ""
    if avisos:
        a = avisos[-1]
        contenido = """  <div class="aviso">
    <b>Aviso del profesor &mdash; %s:</b> %s
    <span class="aviso-meta">&mdash; publicado el %s &middot;
    <a href="/avisos/">ver todos los avisos</a></span>
  </div>
""" % (esc(a["titulo"]), cuerpo_linea(a["cuerpo"]), esc(a["fecha"]))
    nuevo = "<!--AVISO-INICIO-->\n%s<!--AVISO-FIN-->" % contenido
    t2 = re.sub(r"<!--AVISO-INICIO-->.*?<!--AVISO-FIN-->", lambda _m: nuevo,
                t, count=1, flags=re.S)
    if t2 == t:
        return False
    return escribir_si_cambia(PORTADA, t2)


def pagina_avisos(avisos, cuando):
    """Página pública /avisos/ con todos los avisos, del más reciente."""
    bloques = []
    for a in reversed(avisos):
        bloques.append("""  <div class="aviso">
    <p class="aviso-cab"><b>%s</b> <span class="aviso-meta">&mdash;
    %s</span></p>
%s
  </div>""" % (esc(a["titulo"]), esc(a["fecha"]), cuerpo_html(a["cuerpo"])))
    if not bloques:
        bloques.append('  <div class="aviso">Todav&iacute;a no hay avisos publicados.</div>')

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Avisos &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

@@NAV@@

<header class="cabecera">
  <h1>Avisos</h1>
  <p>Los avisos del profesor &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; Avisos</p>

<div class="aviso">
  <b>Esta p&aacute;gina se actualiza sola.</b> Los avisos los publica el profesor
  desde su formulario y aparecen aqu&iacute; y en el recuadro de la
  <a href="/">portada</a>. &Uacute;ltima actualizaci&oacute;n: <b>@@CUANDO@@</b>.
</div>

@@BLOQUES@@

<div class="consejo">
  <b>Si necesitas algo con prisa</b> y no ves ning&uacute;n aviso, mira el
  <a href="/entregas.html">estado de tus entregas</a> o pregunta en clase: los
  avisos de esta p&aacute;gina son los oficiales.
</div>

</main>

@@PIE@@

</body>
</html>
"""
    pagina = (pagina.replace("@@NAV@@", nav("/avisos/"))
                   .replace("@@CUANDO@@", cuando)
                   .replace("@@BLOQUES@@", "\n".join(bloques))
                   .replace("@@PIE@@", pie("Avisos", cuando)))
    return escribir_si_cambia(PAGINA_AVISOS, pagina)


# ---------------------------------------------------------------------
# Ficheros del formulario: listado de alumnos, SMTP y último envío
# ---------------------------------------------------------------------
def leer_csv_alumnos():
    """alumnos.csv -> [(nombre, curso, correo)] conservando el orden."""
    try:
        with open(ALUMNOS_CSV, encoding="utf-8") as fh:
            lineas = fh.read().splitlines()
    except Exception:
        return []
    out = []
    for linea in lineas[1:] if lineas and "correo" in lineas[0].lower() else lineas:
        partes = [p.strip() for p in linea.split(",")]
        if len(partes) < 3 or "@" not in partes[2]:
            continue
        out.append((partes[0], partes[1], partes[2]))
    return out


def leer_familias():
    """familias.csv -> [(nombre de la persona, alumno, correo)].

    Columnas: nombre,alumno,correo (una fila por familia; los hermanos
    comparten fila). El correo va el último por si el nombre trae comas."""
    try:
        with open(FAMILIAS_CSV, encoding="utf-8") as fh:
            lineas = fh.read().splitlines()
    except Exception:
        return []
    out = []
    for linea in lineas[1:] if lineas and "correo" in lineas[0].lower() else lineas:
        partes = [p.strip() for p in linea.split(",")]
        if len(partes) < 3 or "@" not in partes[-1]:
            continue
        nombre, correo = partes[0], partes[-1]
        alumno = ",".join(partes[1:-1]).strip()
        if nombre and correo:
            out.append((nombre, alumno, correo))
    return out


def leer_smtp():
    """Configuración del correo saliente.

    El formulario guarda la configuración en smtp.json y la contraseña aparte,
    en clave.json, para que la página del formulario pueda generarse sin
    llevar nunca la contraseña dentro."""
    cfg = {"host": "mail.colegiovigo.com", "puerto": 465, "usuario": "",
           "contrasena": "", "remitente_nombre": "Profesor",
           "remitente_correo": ""}
    try:
        with open(SMTP_JSON, encoding="utf-8") as fh:
            dato = json.load(fh)
        if isinstance(dato, dict):
            cfg.update({k: v for k, v in dato.items() if k in cfg})
    except Exception:
        pass
    try:
        with open(CLAVE_JSON, encoding="utf-8") as fh:
            clave = json.load(fh)
        if isinstance(clave, dict) and clave.get("contrasena"):
            cfg["contrasena"] = clave["contrasena"]
    except Exception:
        pass
    return cfg


def leer_json(ruta, por_defecto):
    try:
        with open(ruta, encoding="utf-8") as fh:
            dato = json.load(fh)
        return dato if isinstance(dato, dict) else por_defecto
    except Exception:
        return por_defecto


def leer_calendario():
    """Eventos del calendario de plazos, ya validados y ordenados por fecha."""
    datos = leer_json(CALENDARIO_JSON, {})
    eventos = []
    for e in datos.get("eventos", []):
        if not isinstance(e, dict):
            continue
        fecha = str(e.get("fecha", ""))
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", fecha):
            continue
        tipo = e.get("tipo", "otro")
        if tipo not in TIPOS_EVENTO:
            tipo = "otro"
        eventos.append({"fecha": fecha, "tipo": tipo,
                        "titulo": str(e.get("titulo", ""))[:140],
                        "detalle": str(e.get("detalle", ""))[:400]})
    eventos.sort(key=lambda e: (e["fecha"], e["titulo"]))
    return eventos


def leer_diario():
    """Entradas del diario de clase, de la más reciente a la más antigua."""
    datos = leer_json(DIARIO_JSON, {})
    entradas = []
    for e in datos.get("entradas", []):
        if not isinstance(e, dict):
            continue
        fecha = str(e.get("fecha", ""))
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", fecha):
            continue
        # la hora es el periodo de clase ("2ª hora (mañana) — Almacenaje…")
        # o, en las entradas antiguas, la hora del reloj
        hora = str(e.get("hora", "")).strip()[:70]
        if not re.match(r"^(\d{1,2}:\d{2}|\d{1,2}ª hora \((mañana|tarde)\).{0,64})$", hora):
            hora = ""
        # sello de escritura (fecha + hora de reloj): sólo para exportar en
        # formato jrnl; si la entrada no lo trae, se monta con lo que hay
        ts = str(e.get("ts", "")).strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", ts):
            ts = fecha + " " + (hora if re.match(r"^\d{1,2}:\d{2}$", hora) else "00:00")
        entradas.append({
            "fecha": fecha,
            "hora": hora,
            "texto": str(e.get("texto", ""))[:8000],
            "etiquetas": [str(t).strip()[:30] for t in e.get("etiquetas", [])
                          if isinstance(t, str) and t.strip()][:6],
            "ts": ts,
        })
    entradas = [e for e in entradas if e["texto"]]
    entradas.sort(key=lambda e: (e["fecha"], e["ts"]), reverse=True)
    return entradas


# ---------------------------------------------------------------------
# Buzón de correo recibido (IMAP, sólo lectura)
# ---------------------------------------------------------------------
def decodificar_cabecera(valor):
    """Cabecera MIME ('=?utf-8?b?...?=') en texto normal."""
    if not valor:
        return ""
    try:
        trozos = decode_header(valor)
    except Exception:
        return str(valor)
    partes = []
    for txt, cs in trozos:
        if isinstance(txt, bytes):
            partes.append(txt.decode(cs or "utf-8", "replace"))
        else:
            partes.append(txt)
    return "".join(partes).strip()


def fecha_correo(valor):
    """'Thu, 17 Dec 2026 18:18:49 +0000' -> '17/12/2026 18:18'."""
    try:
        d = parsedate_to_datetime(valor)
        if d is None:
            return ""
        return d.astimezone().strftime("%d/%m/%Y %H:%M")
    except Exception:
        return ""


def texto_correo(msg):
    """Cuerpo del correo en texto normal: prefiere text/plain y, si sólo
    hay HTML, se quitan las etiquetas. Se corta en BUZON_CUERPO."""
    partes = []
    for p in msg.walk():
        if p.get_content_maintype() == "multipart" or p.get_filename():
            continue
        ct = (p.get_content_type() or "").lower()
        if ct == "text/plain":
            partes.append((0, p))
        elif ct == "text/html":
            partes.append((1, p))
    if not partes:
        return ""
    partes.sort(key=lambda x: x[0])
    p = partes[0][1]
    datos = p.get_payload(decode=True) or b""
    cs = p.get_content_charset() or "utf-8"
    try:
        texto = datos.decode(cs, "replace")
    except Exception:
        texto = datos.decode("utf-8", "replace")
    if (p.get_content_type() or "").lower() == "text/html":
        texto = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", texto)
        texto = re.sub(r"(?s)<[^>]+>", " ", texto)
        texto = html.unescape(texto)
        texto = re.sub(r"[ \t\r\f\v]+", " ", texto)
        texto = re.sub(r"\n\s*\n+", "\n\n", texto)
    return texto.strip()[:BUZON_CUERPO]


def adjuntos_correo(msg):
    """Nombres de los archivos que trae el correo (sólo los nombres)."""
    nombres = []
    for p in msg.walk():
        nom = p.get_filename()
        if nom:
            nombres.append(decodificar_cabecera(nom)[:80])
    return nombres[:8]


def descargar_buzon(viejos):
    """Últimos BUZON_MAX correos del buzón. `viejos` es la lista que ya
    había guardada: los cuerpos que ya se descargaron se reutilizan, así
    que sólo se baja lo nuevo. Devuelve (mensajes, error)."""
    cfg = leer_smtp()
    if not cfg.get("usuario") or not cfg.get("contrasena"):
        raise RuntimeError("falta el usuario o la contraseña del correo")
    cache = {}
    for m in viejos:
        if isinstance(m, dict) and m.get("uid"):
            cache[str(m["uid"])] = m
    M = imaplib.IMAP4_SSL(cfg["host"], 993, timeout=25)
    try:
        M.login(cfg["usuario"], cfg["contrasena"])
        M.select("INBOX")
        typ, data = M.uid("search", None, "ALL")
        if typ != "OK":
            raise RuntimeError("no se pudo buscar en el buzón")
        uids = [u.decode() for u in (data[0] or b"").split()]
        recientes = uids[-BUZON_MAX:]
        if not recientes:
            return [], ""
        # cabeceras de todos (es poco volumen)
        typ, data = M.uid("fetch", ",".join(recientes),
                          "(UID FLAGS RFC822.SIZE "
                          "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
        cab = {}
        for item in data or []:
            if not isinstance(item, tuple) or len(item) != 2:
                continue
            meta = item[0].decode("utf-8", "replace")
            mu = re.search(r"UID (\d+)", meta)
            if not mu:
                continue
            bloque = item[1] or b""
            msg = message_from_bytes(bloque)
            nombre, correo = parseaddr(msg.get("From", ""))
            ms = re.search(r"RFC822\.SIZE (\d+)", meta)
            cab[mu.group(1)] = {
                "uid": int(mu.group(1)),
                "de": decodificar_cabecera(nombre) or correo,
                "correo": correo,
                "asunto": decodificar_cabecera(msg.get("Subject", ""))
                          or "(sin asunto)",
                "fecha": fecha_correo(msg.get("Date", "")),
                "leido": "\\Seen" in meta,
                "tam": int(ms.group(1)) if ms else 0,
            }
        # el cuerpo sólo de los que no teníamos guardados
        faltan = [u for u in recientes
                  if u not in cache and cab.get(u)
                  and cab[u]["tam"] <= BUZON_TAM_MAX]
        cuerpos = {}
        if faltan:
            typ, data = M.uid("fetch", ",".join(faltan), "(UID BODY.PEEK[])")
            for item in data or []:
                if isinstance(item, tuple) and len(item) == 2:
                    mu = re.search(r"UID (\d+)", item[0].decode("utf-8",
                                                               "replace"))
                    if mu:
                        cuerpos[mu.group(1)] = item[1] or b""
    finally:
        try:
            M.logout()
        except Exception:
            pass
    mensajes = []
    for u in reversed(recientes):        # del más reciente al más antiguo
        c = cab.get(u)
        if not c:
            continue
        if u in cuerpos:
            msg = message_from_bytes(cuerpos[u])
            cuerpo, adj = texto_correo(msg), adjuntos_correo(msg)
        elif u in cache:
            cuerpo = cache[u].get("cuerpo", "")
            adj = cache[u].get("adjuntos", [])
        else:
            cuerpo, adj = "", []
        m = dict(c)
        m["cuerpo"] = cuerpo
        m["adjuntos"] = adj
        if not cuerpo and u not in cache and c["tam"] > BUZON_TAM_MAX:
            m["nota"] = "Correo demasiado grande para mostrarlo aquí."
        mensajes.append(m)
    return mensajes, ""


def leer_buzon():
    """Correos recibidos para la pestaña «Correo recibido».

    Devuelve (mensajes, error). Sólo se conecta con el servidor de correo
    cada BUZON_TTL segundos: la fecha de la última comprobación está en
    buzón.hora, un ficherito de una línea, para que buzón.json sólo se
    reescriba cuando cambian los correos (la tarjeta no gasta)."""
    mensajes, error = [], ""
    viejo = leer_json(BUZON_JSON, {})
    if isinstance(viejo.get("mensajes"), list):
        mensajes = [m for m in viejo["mensajes"] if isinstance(m, dict)]
    if isinstance(viejo.get("error"), str):
        error = viejo["error"]
    hace = None
    try:
        with open(BUZON_HORA, encoding="utf-8") as fh:
            hace = datetime.datetime.strptime(fh.read().strip(),
                                              "%d/%m/%Y %H:%M:%S")
    except Exception:
        hace = None
    if hace is not None and (datetime.datetime.now() - hace).total_seconds() < BUZON_TTL:
        return mensajes, error
    try:
        mensajes, error = descargar_buzon(mensajes)
    except Exception as e:
        error = str(e)[:200]
        print("[buzón] no se pudo comprobar: %s" % error)
    try:
        tmp = BUZON_HORA + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
        os.replace(tmp, BUZON_HORA)
    except Exception:
        pass
    contenido = json.dumps({"mensajes": mensajes, "error": error},
                           ensure_ascii=False, indent=1)
    escribir_si_cambia(BUZON_JSON, contenido.replace("<", "\\u003c"))
    return mensajes, error


def buzon_hora():
    """Fecha de la última comprobación del buzón (vacío si aún no hubo)."""
    try:
        with open(BUZON_HORA, encoding="utf-8") as fh:
            return fh.read().strip() or "aún no se ha comprobado"
    except Exception:
        return "aún no se ha comprobado"


def fecha_larga(iso):
    """'2026-12-18' -> 'viernes, 18 de diciembre' (para el calendario)."""
    try:
        d = datetime.datetime.strptime(iso, "%Y-%m-%d").date()
    except ValueError:
        return iso
    dias = ["lunes", "martes", "mi&eacute;rcoles", "jueves", "viernes",
            "s&aacute;bado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
             "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    return "%s, %d de %s" % (dias[d.weekday()], d.day, meses[d.month - 1])


def fecha_corta_iso(iso):
    """'2026-12-18' -> '18/12'."""
    try:
        d = datetime.datetime.strptime(iso, "%Y-%m-%d").date()
        return "%d/%02d" % (d.day, d.month)
    except ValueError:
        return iso


def dias_restantes(iso, hoy=None):
    """Días que faltan hasta la fecha; negativo si ya pasó."""
    hoy = hoy or datetime.date.today()
    try:
        d = datetime.datetime.strptime(iso, "%Y-%m-%d").date()
    except ValueError:
        return None
    return (d - hoy).days


def tamano(bytes_):
    """1234567 -> '1,2 MB'"""
    try:
        b = float(bytes_)
    except (TypeError, ValueError):
        return "?"
    for unidad in ("B", "KB", "MB", "GB"):
        if b < 1024 or unidad == "GB":
            if unidad == "B":
                return "%d %s" % (b, unidad)
            return ("%.1f %s" % (b, unidad)).replace(".", ",")
        b /= 1024.0
    return "?"


def ultimo_copia():
    """Fecha del último respaldo, para el aviso de gestión."""
    d = leer_json(COPIA_JSON, {})
    cuando = str(d.get("cuando", "")).strip()
    estado = str(d.get("estado", "")).strip()
    detalle = str(d.get("detalle", "")).strip()
    if not cuando:
        return "todavía no hay ninguna"
    if estado == "ok":
        return cuando + " ✓"
    if estado == "sin-usb":
        return "%s (sin disco enchufado)" % cuando
    return "%s (%s)" % (cuando, detalle or estado)


def leer_resultados():
    try:
        with open(RESULTADO, encoding="utf-8") as fh:
            dato = json.load(fh)
        if isinstance(dato, dict) and isinstance(dato.get("resultados"), dict):
            return dato
    except Exception:
        pass
    return {"cuando": "", "resultados": {}}


def escribir_resultados(dato):
    return escribir_si_cambia(RESULTADO, json.dumps(dato, ensure_ascii=False,
                                                    indent=1) + "\n", dueno=None)


def registrar(texto):
    """Log del correo: sólo se añade una línea cuando algo ha pasado."""
    try:
        with open(LOG_CORREO, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                                  texto))
    except Exception:
        pass


JS_FORM = """
var TOK = "@@TOKEN@@";
function dos(n) { return (n < 10 ? "0" : "") + n; }
function decir(id, txt, clase) {
  var e = document.getElementById(id);
  e.textContent = txt;
  e.className = clase || "";
}
async function put(url, cuerpo, tipo) {
  var h = { "X-Aviso-Token": TOK };
  if (tipo) h["Content-Type"] = tipo;
  return fetch(url, { method: "PUT", headers: h, body: cuerpo });
}

/* ---------- 1 · publicar un aviso ---------- */
document.getElementById("fAviso").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var t = document.getElementById("titulo").value.trim();
  var c = document.getElementById("cuerpo").value.trim();
  if (!t || !c) { decir("eAviso", "Falta el título o el texto del aviso.", "estado-mal"); return; }
  decir("eAviso", "Guardando…", "estado-par");
  try {
    var r = await fetch("/avisos/avisos.txt", { cache: "no-store" });
    var viejo = r.ok ? await r.text() : "";
    var d = new Date();
    var marca = "### [" + dos(d.getDate()) + "/" + dos(d.getMonth() + 1) + "/" +
                d.getFullYear() + " " + dos(d.getHours()) + ":" + dos(d.getMinutes()) + "] ";
    var g = await put("/g/avisos.txt", marca + t + "\\n" + c + "\\n\\n" + viejo);
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eAviso", "Aviso publicado ✓  En unos segundos aparece en la portada y en Avisos.", "estado-ok");
    document.getElementById("titulo").value = "";
    document.getElementById("cuerpo").value = "";
  } catch (e) {
    decir("eAviso", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

/* ---------- 2 · enviar por correo ---------- */
function elegidos() {
  var out = [];
  document.querySelectorAll('input[type=checkbox][data-correo]:checked').forEach(function (x) {
    out.push({ nombre: x.getAttribute("data-nombre"),
               curso: x.getAttribute("data-curso"),
               correo: x.getAttribute("data-correo") });
  });
  return out;
}
function marcar(todo, curso) {
  document.querySelectorAll('input[type=checkbox][data-correo]').forEach(function (x) {
    if ((!curso || x.getAttribute("data-curso") === curso) && x.checked !== todo) {
      x.checked = todo;
      x.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });
}
function marcarCurso(boton, todo) {
  marcar(todo, boton.getAttribute("data-curso"));
}
/* Deja el paquete en la cola y espera el resultado del servidor (el cron lo
   manda en menos de un minuto). `colectivo` dice cómo se le llama a quien lo
   recibe: ["alumno","alumnos"] o ["familia","familias"]. */
async function mandarCola(paquete, idEstado, idDetalle, colectivo, limpiar) {
  var n = 0;
  var conAdj = paquete.adjuntos && paquete.adjuntos.length
    ? " + " + paquete.adjuntos.length + " adjunto" +
      (paquete.adjuntos.length > 1 ? "s" : "") : "";
  decir(idEstado, "En cola: se enviará en menos de un minuto… (" +
        paquete.destinatarios.length + " destinatario" +
        (paquete.destinatarios.length > 1 ? "s" : "") + conAdj + ")", "estado-par");
  try {
    var g = await put("/g/cola/" + paquete.id + ".json", JSON.stringify(paquete),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    if (limpiar) limpiar();        /* los adjuntos ya están en la cola */
  } catch (e) {
    decir(idEstado, "No se ha podido encolar: " + e.message, "estado-mal");
    return;
  }
  var reloj = setInterval(async function () {
    n++;
    try {
      var r = await fetch("/g/resultado.json", { headers: { "X-Aviso-Token": TOK },
                                                 cache: "no-store" });
      if (r.ok) {
        var d = await r.json();
        var m = d.resultados && d.resultados[paquete.id];
        if (m) { clearInterval(reloj); pintarEnvio(m, idEstado, idDetalle, colectivo); return; }
      }
    } catch (e) { /* seguimos esperando */ }
    if (n >= 40) {
      clearInterval(reloj);
      decir(idEstado, "Todavía no hay respuesta del servidor. Recarga la página dentro de un minuto.", "estado-mal");
    }
  }, 3000);
}

function paqueteNuevo(dest, asunto, cuerpo, adjuntos) {
  var p = { id: Date.now() + "-" + Math.random().toString(36).slice(2, 7),
           asunto: asunto, cuerpo: cuerpo, destinatarios: dest,
           cuando: new Date().toLocaleString("es-ES") };
  if (adjuntos && adjuntos.length) p.adjuntos = adjuntos;
  return p;
}

/* ---------- adjuntos ---------- */
var MAX_ADJ_N = 5, MAX_ADJ_BYTES = 20 * 1024 * 1024;

function tamano(b) {
  if (b < 1024) return b + " B";
  if (b < 1024 * 1024) return (b / 1024).toFixed(0) + " KB";
  return (b / (1024 * 1024)).toFixed(1) + " MB";
}

/* Lee el input de archivos y deja la lista pintada. Devuelve un objeto
   con `.lista()` (para el paquete) y `.vaciar()`. */
function gestorAdjuntos(idInput, idLista) {
  var input = document.getElementById(idInput);
  var cont = document.getElementById(idLista);
  var elegidos = [];          /* {nombre, tipo, datos(base64), tam} */
  var gen = 0;                /* nº de veces que se ha vaciado la lista */
  if (!input) return { lista: function () { return []; }, vaciar: function () {} };

  function pintar() {
    cont.innerHTML = "";
    elegidos.forEach(function (a, i) {
      var li = document.createElement("li");
      var n = document.createElement("span");
      n.className = "a-nombre"; n.textContent = a.nombre;
      var t = document.createElement("span");
      t.className = "a-tam"; t.textContent = tamano(a.tam);
      var b = document.createElement("button");
      b.type = "button"; b.className = "a-quitar"; b.textContent = "quitar";
      b.setAttribute("aria-label", "Quitar " + a.nombre);
      b.addEventListener("click", function () { elegidos.splice(i, 1); pintar(); });
      li.appendChild(n); li.appendChild(t); li.appendChild(b);
      cont.appendChild(li);
    });
  }

  function leer(f) {
    return new Promise(function (ok, mal) {
      var fr = new FileReader();
      fr.onload = function () {
        var d = String(fr.result || "");
        var i = d.indexOf("base64,");
        ok({ nombre: f.name, tipo: f.type || "application/octet-stream",
             datos: i >= 0 ? d.slice(i + 7) : "", tam: f.size });
      };
      fr.onerror = function () { mal(new Error("no se pudo leer " + f.name)); };
      fr.readAsDataURL(f);
    });
  }

  input.addEventListener("change", async function () {
    var aviso = document.getElementById(input.id + "Aviso");
    var decir = function (t, clase) {
      if (aviso) { aviso.textContent = t; aviso.className = clase || "ayuda"; }
    };
    decir("");
    var miGen = gen;               /* si se vacía la lista mientras leemos,
                                      lo que se acabe de leer no se guarda */
    var nuevos = Array.prototype.slice.call(input.files);
    input.value = "";
    for (var i = 0; i < nuevos.length; i++) {
      var f = nuevos[i];
      if (elegidos.length >= MAX_ADJ_N) {
        decir("Sólo se pueden adjuntar " + MAX_ADJ_N + " archivos: se ha dejado fuera «" +
              f.name + "».", "estado-mal");
        continue;
      }
      if (elegidos.some(function (a) { return a.nombre === f.name && a.tam === f.size; })) {
        continue;                     /* el mismo archivo dos veces: no */
      }
      var total = elegidos.reduce(function (s, a) { return s + a.tam; }, 0);
      if (total + f.size > MAX_ADJ_BYTES) {
        decir("No caben más archivos: el límite son " + tamano(MAX_ADJ_BYTES) +
              " en total («" + f.name + "» pesa " + tamano(f.size) + ").", "estado-mal");
        continue;
      }
      try {
        var leido = await leer(f);
        if (miGen !== gen) return;        /* se ha vaciado: fuera */
        if (elegidos.some(function (a) {
              return a.nombre === leido.nombre && a.tam === leido.tam;
            })) continue;                 /* el mismo archivo dos veces: no */
        elegidos.push(leido);
      } catch (e) {
        decir("No se ha podido leer «" + f.name + "».", "estado-mal");
      }
    }
    if (miGen === gen) pintar();
  });

  return {
    lista: function () { return elegidos; },
    vaciar: function () { gen++; elegidos = []; pintar(); }
  };
}

var adjAlumnos = gestorAdjuntos("adj", "listaAdj");
var adjFamilias = gestorAdjuntos("adjF", "listaAdjF");

document.getElementById("fCorreo").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var dest = elegidos();
  var asunto = document.getElementById("asunto").value.trim();
  var cuerpo = document.getElementById("texto").value.trim();
  if (!dest.length) { decir("eCorreo", "No has marcado a ningún alumno.", "estado-mal"); return; }
  if (!asunto || !cuerpo) { decir("eCorreo", "Falta el asunto o el texto del correo.", "estado-mal"); return; }
  await mandarCola(paqueteNuevo(dest, asunto, cuerpo, adjAlumnos.lista()),
                   "eCorreo", "detalle", ["alumno", "alumnos"],
                   function () { adjAlumnos.vaciar(); });
});

/* ---------- 2 · correo a las familias ---------- */
function elegidosFamilias() {
  var out = [];
  document.querySelectorAll('input[type=checkbox][data-f-correo]:checked').forEach(function (x) {
    out.push({ nombre: x.getAttribute("data-f-nombre"),
               curso: "", correo: x.getAttribute("data-f-correo") });
  });
  return out;
}
function marcarFamilias(todo) {
  document.querySelectorAll('input[type=checkbox][data-f-correo]').forEach(function (x) {
    if (x.checked !== todo) {
      x.checked = todo;
      x.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });
}
document.getElementById("fFamilias").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var dest = elegidosFamilias();
  var asunto = document.getElementById("asuntoF").value.trim();
  var cuerpo = document.getElementById("textoF").value.trim();
  if (!dest.length) { decir("eFamilias", "No has marcado a ninguna familia.", "estado-mal"); return; }
  if (!asunto || !cuerpo) { decir("eFamilias", "Falta el asunto o el texto del correo.", "estado-mal"); return; }
  await mandarCola(paqueteNuevo(dest, asunto, cuerpo, adjFamilias.lista()),
                   "eFamilias", "detalleFamilias", ["familia", "familias"],
                   function () { adjFamilias.vaciar(); });
});

/* ---------- 3 · listado de familias ---------- */
document.getElementById("fFamiliasCsv").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  try {
    var g = await put("/g/familias.csv", document.getElementById("csvFamilias").value,
                      "text/plain; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eFamiliasCsv", "Listado guardado ✓", "estado-ok");
  } catch (e) {
    decir("eFamiliasCsv", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

function pintarEnvio(m, idEstado, idDetalle, colectivo) {
  idEstado = idEstado || "eCorreo";
  idDetalle = idDetalle || "detalle";
  colectivo = colectivo || ["alumno", "alumnos"];
  var e = document.getElementById(idEstado);
  if (m.error) {
    e.className = "estado-mal";
    e.textContent = "No se ha podido enviar: " + m.error;
    return;
  }
  if (m.enviados === m.total) {
    e.className = "estado-ok";
    e.textContent = "Enviado ✓ a " + m.enviados + " " +
                    colectivo[m.enviados === 1 ? 0 : 1] + ".";
  } else {
    e.className = "estado-par";
    e.textContent = "Enviado a " + m.enviados + " de " + m.total + ".";
  }
  var ul = document.getElementById(idDetalle);
  ul.innerHTML = "";
  (m.con_error || []).forEach(function (f) {
    var li = document.createElement("li");
    li.textContent = f.correo + " — " + (f.error || "error");
    ul.appendChild(li);
  });
}

/* ---------- 3 · listado de alumnos ---------- */
document.getElementById("fCsv").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  try {
    var g = await put("/g/alumnos.csv", document.getElementById("csv").value,
                      "text/plain; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eCsv", "Listado guardado ✓", "estado-ok");
  } catch (e) {
    decir("eCsv", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

/* ---------- 4 · configuración del correo ---------- */
document.getElementById("fSmtp").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var cfg = {
    host: document.getElementById("sHost").value.trim(),
    puerto: parseInt(document.getElementById("sPuerto").value, 10) || 465,
    usuario: document.getElementById("sUsuario").value.trim(),
    remitente_nombre: document.getElementById("sNombre").value.trim(),
    remitente_correo: document.getElementById("sCorreo").value.trim()
  };
  try {
    var g = await put("/g/smtp.json", JSON.stringify(cfg),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    var clave = document.getElementById("sClave").value;
    if (clave) {
      var g2 = await put("/g/clave.json", JSON.stringify({ contrasena: clave }),
                         "application/json; charset=utf-8");
      if (!g2.ok) throw new Error("HTTP " + g2.status);
      document.getElementById("sClave").value = "";
    }
    decir("eSmtp", "Configuración guardada ✓", "estado-ok");
  } catch (e) {
    decir("eSmtp", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

/* ---------- pestañas ---------- */
(function () {
  function mostrar(p, guardar) {
    if (!document.getElementById("p-" + p)) p = "avisos";
    document.querySelectorAll(".pestana").forEach(function (b) {
      var activa = b.getAttribute("data-p") === p;
      b.classList.toggle("activa", activa);
      if (b.hasAttribute("data-p")) b.setAttribute("aria-pressed", activa ? "true" : "false");
    });
    document.querySelectorAll(".panel").forEach(function (s) {
      s.classList.toggle("activa", s.id === "p-" + p);
    });
    if (guardar) { try { localStorage.setItem("gestion-pestanas", p); } catch (e) {} }
  }
  document.querySelectorAll("button.pestana").forEach(function (b) {
    b.addEventListener("click", function () { mostrar(b.getAttribute("data-p"), true); });
  });
  var p = null;
  try { p = localStorage.getItem("gestion-pestanas"); } catch (e) {}
  /* /gestion/?p=correo llega desde las páginas de Notas: abre esa pestaña */
  try {
    var q = new URLSearchParams(location.search).get("p");
    if (q && document.getElementById("p-" + q)) p = q;
  } catch (e) {}
  mostrar(p || "avisos", false);
  document.addEventListener("click", function (e) {
    var h = e.target && e.target.closest && e.target.closest("[data-ver-pestana]");
    if (h) mostrar(h.getAttribute("data-ver-pestana"), true);
  });
})();

/* ---------- 5 · calendario de plazos ---------- */
var CALENDARIO = [];
try {
  var _cal = JSON.parse(document.getElementById("datosCalendario").textContent);
  if (_cal && Array.isArray(_cal.eventos)) CALENDARIO = _cal.eventos;
} catch (e) {}

function isoHoy() {
  var d = new Date();
  return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" +
         ("0" + d.getDate()).slice(-2);
}

function pintarEventos() {
  var cont = document.getElementById("listaEventos");
  var hoy = isoHoy();
  var prox = CALENDARIO.filter(function (e) { return e.fecha >= hoy; });
  var pas = CALENDARIO.filter(function (e) { return e.fecha < hoy; }).reverse();
  var html = "";
  function fila(e, i, pasado) {
    var d = Math.round((new Date(e.fecha + "T00:00:00") - new Date(hoy + "T00:00:00")) / 86400000);
    var cuenta = pasado ? "" :
      (d === 0 ? '<span class="chip chip-otro">hoy</span>' :
       d === 1 ? '<span class="chip chip-otro">ma&ntilde;ana</span>' :
                 '<span class="chip chip-otro">faltan ' + d + ' d&iacute;as</span>');
    return '<div class="ev' + (pasado ? " pasado" : "") + '">' +
      '<span class="fecha">' + e.fecha.slice(8) + "/" + e.fecha.slice(5, 7) + "</span>" +
      '<span class="cuerpo"><b>' + escapa(e.titulo) + "</b>" +
      '<span class="chip chip-' + e.tipo + '">' + TIPO[e.tipo] + "</span>" + cuenta +
      (e.detalle ? '<br><span class="detalle">' + escapa(e.detalle) + "</span>" : "") +
      "</span>" +
      '<button type="button" class="btn-peligro" data-borrar-ev="' + i +
      '" aria-label="Borrar evento: ' + escapa(e.titulo) + '">borrar</button>' +
      "</div>";
  }
  CALENDARIO.forEach(function (e, i) {
    if (e.fecha >= hoy) html += fila(e, i, false);
  });
  if (!prox.length) html += '<p class="ayuda">Todav&iacute;a no hay nada pr&oacute;ximo.</p>';
  if (pas.length) {
    html += '<h3 style="margin:18px 0 6px;color:#5b6770">Ya pasaron</h3>';
    pas.forEach(function (e) { html += fila(e, CALENDARIO.indexOf(e), true); });
  }
  cont.innerHTML = html;
}
function escapa(t) {
  var d = document.createElement("div");
  d.textContent = t || "";
  return d.innerHTML;
}
var TIPO = { entrega: "Entrega", examen: "Examen", clase: "Clase", otro: "Importante" };

document.getElementById("fEvento").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var fecha = document.getElementById("evFecha").value;
  var titulo = document.getElementById("evTitulo").value.trim();
  if (!fecha || !titulo) { decir("eEvento", "Falta la fecha o el título.", "estado-mal"); return; }
  CALENDARIO.push({ fecha: fecha, tipo: document.getElementById("evTipo").value,
                    titulo: titulo, detalle: document.getElementById("evDetalle").value.trim() });
  CALENDARIO.sort(function (a, b) { return a.fecha < b.fecha ? -1 : a.fecha > b.fecha ? 1 : 0; });
  decir("eEvento", "Guardando…", "estado-par");
  try {
    var g = await put("/g/calendario.json", JSON.stringify({ eventos: CALENDARIO }),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eEvento", "Guardado ✓ En unos segundos aparece en /calendario/.", "estado-ok");
    document.getElementById("evTitulo").value = "";
    document.getElementById("evDetalle").value = "";
    pintarEventos();
  } catch (e) {
    decir("eEvento", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

document.getElementById("listaEventos").addEventListener("click", async function (ev) {
  var b = ev.target.closest("[data-borrar-ev]");
  if (!b) return;
  var i = parseInt(b.getAttribute("data-borrar-ev"), 10);
  if (!confirm("¿Borrar este evento del calendario?")) return;
  CALENDARIO.splice(i, 1);
  try {
    var g = await put("/g/calendario.json", JSON.stringify({ eventos: CALENDARIO }),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    pintarEventos();
  } catch (e) { alert("No se ha podido borrar: " + e.message); }
});

/* ---------- 6 · diario de clase ---------- */
var DIARIO = [];
/* Sello de escritura (fecha + hora del reloj) para exportar en formato jrnl:
   si la entrada no lo trae, se monta con su hora de clase o a las 00:00 */
function conSello(lista) {
  return (lista || []).map(function (e) {
    if (!e.ts) {
      var m = /^(\\d{1,2}):(\\d{2})$/.exec(e.hora || "");
      e.ts = e.fecha + " " +
             (m ? ("0" + m[1]).slice(-2) + ":" + m[2] : "00:00");
    }
    return e;
  });
}
try {
  var _dia = JSON.parse(document.getElementById("datosDiario").textContent);
  if (_dia && Array.isArray(_dia.entradas)) DIARIO = conSello(_dia.entradas);
} catch (e) {}

/* Marcas de las hojas oficiales del centro: [tipo, desde, hasta, detalle, cursos] */
var MARCAS = @@MARCAS@@;
/* Horario: clave "0" = lunes … "4" = viernes; clase = [mañana/tarde, nº, materia] */
var HORARIO = @@HORARIO@@;
var ORDEN_MARCAS = ["festivo", "graduacion", "evaluacion", "junta", "notas",
                    "pendientes", "festas", "proyecto", "fct"];
var NOMBRE_MARCA = {
  festivo: "Festivo", graduacion: "Graduación",
  evaluacion: "Evaluación", junta: "Junta de evaluación",
  notas: "Notas", pendientes: "Pendientes", festas: "Festas escolares",
  proyecto: "Proyecto / clase obligatoria", fct: "FCT"
};
var MAPA = {};
(function () {
  function sumar(iso, n) {
    var d = new Date(iso + "T00:00:00");
    d.setDate(d.getDate() + n);
    return d.getFullYear() + "-" + dos(d.getMonth() + 1) + "-" + dos(d.getDate());
  }
  MARCAS.forEach(function (m) {
    var actual = m[1], i = 0;
    while (actual <= m[2] && i < 400) {
      (MAPA[actual] = MAPA[actual] || []).push(
        { tipo: m[0], texto: m[3], cursos: m[4] });
      actual = sumar(actual, 1);
      i++;
    }
  });
})();
var miniAnio, miniMes, filtroDia = null;

function pintarDiario() {
  var cont = document.getElementById("listaDiario");
  var lista = DIARIO.filter(function (e) { return !filtroDia || e.fecha === filtroDia; });
  var html = "";
  var diaActual = null;
  lista.forEach(function (e, i) {
    if (e.fecha !== diaActual) {
      diaActual = e.fecha;
      html += '<div class="diario-dia">' +
        (e.fecha === isoHoy() ? "Hoy &middot; " : "") + escapa(fechaBonita(e.fecha)) + "</div>";
    }
    html += '<div class="entrada"><div class="cab"><span class="hora">' +
      (e.hora ? escapa(e.hora) : "") + "</span><span>" +
      (e.etiquetas || []).map(function (t) { return '<span class="etiqueta">#' + escapa(t) + "</span>"; }).join("") +
      '<button type="button" class="btn-peligro" data-borrar-ent="' + i +
      '" aria-label="Borrar entrada del ' + escapa(fechaBonita(e.fecha)) + '">borrar</button>' +
      '</span></div><div class="texto">' + escapa(e.texto) + "</div></div>";
  });
  if (!lista.length) {
    if (filtroDia === isoHoy()) {
      html = '<p class="ayuda">Hoy a&uacute;n no hay entradas: escribe la primera arriba. ' +
             '<a href="#" data-quitar-filtro>Ver todas las entradas</a></p>';
    } else if (filtroDia) {
      html = '<p class="ayuda">Ese d&iacute;a no hay entradas. ' +
             '<a href="#" data-quitar-filtro>Ver todas las entradas</a></p>';
    } else {
      html = '<p class="ayuda">Todav&iacute;a no has escrito nada en el diario.</p>';
    }
  } else if (filtroDia) {
    var que = filtroDia === isoHoy()
      ? "hoy, " + escapa(fechaBonita(filtroDia))
      : escapa(fechaBonita(filtroDia));
    html = '<p class="ayuda">Mostrando s&oacute;lo <b>' + que +
           '</b>. <a href="#" data-quitar-filtro>Ver todas las entradas</a></p>' + html;
  }
  cont.innerHTML = html;
  pintarMini();
}

function fechaBonita(iso) {
  var d = new Date(iso + "T00:00:00");
  if (isNaN(d)) return iso;
  var dias = ["domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"];
  var meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
               "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
  return dias[d.getDay()] + ", " + d.getDate() + " de " + meses[d.getMonth()] + " de " + d.getFullYear();
}

function leyendaMini() {
  var items = ORDEN_MARCAS.map(function (t) {
    return '<span><i class="li-' + t + '"></i>' + NOMBRE_MARCA[t] + "</span>";
  });
  items.push('<span><i class="li-ent"></i>d&iacute;a con entradas</span>');
  items.push('<span><i class="li-hoy"></i>hoy</span>');
  return '<div class="leyenda-mini">' + items.join("") + "</div>";
}

function pintarMini() {
  var cont = document.getElementById("miniCal");
  var marcados = {};
  DIARIO.forEach(function (e) { marcados[e.fecha] = (marcados[e.fecha] || 0) + 1; });
  var hoy = isoHoy();
  var primero = new Date(miniAnio, miniMes, 1);
  var dias = new Date(miniAnio, miniMes + 1, 0).getDate();
  var hueco = (primero.getDay() + 6) % 7;          // lunes = 0
  var meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
               "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
  var html = '<div class="mes"><button type="button" data-mini="-1" aria-label="Mes anterior">&#9664;</button>' +
    "<b>" + meses[miniMes] + " " + miniAnio + "</b>" +
    '<button type="button" data-mini="1" aria-label="Mes siguiente">&#9654;</button></div>' +
    '<table><caption class="sr-only">Calendario de ' + meses[miniMes] + " " + miniAnio + '</caption>' +
    '<tr><th scope="col" aria-label="lunes">lu</th><th scope="col" aria-label="martes">ma</th>' +
    '<th scope="col" aria-label="miércoles">mi</th><th scope="col" aria-label="jueves">ju</th>' +
    '<th scope="col" aria-label="viernes">vi</th><th scope="col" aria-label="sábado">s&aacute;</th>' +
    '<th scope="col" aria-label="domingo">do</th></tr><tr>';
  for (var i = 0; i < hueco; i++) html += '<td class="vacio"></td>';
  for (var d = 1; d <= dias; d++) {
    var iso = miniAnio + "-" + ("0" + (miniMes + 1)).slice(-2) + "-" + ("0" + d).slice(-2);
    var marcas = MAPA[iso] || [];
    var tipo = null;
    ORDEN_MARCAS.forEach(function (t) {
      if (!tipo && marcas.some(function (x) { return x.tipo === t; })) tipo = t;
    });
    var cls = ["dia"];
    if (tipo) cls.push("m-" + tipo);
    if (marcados[iso]) cls.push("ent");
    if (iso === hoy) cls.push("hoy");
    if (iso === filtroDia) cls.push("sel");
    var tit = marcas.map(function (x) { return x.texto + " (" + x.cursos + ")"; });
    if (marcados[iso]) {
      tit.push(marcados[iso] + (marcados[iso] === 1
        ? " entrada en el diario" : " entradas en el diario"));
    }
    if (iso === hoy) tit.push("hoy");
    var etiqueta = fechaBonita(iso) + (tit.length ? ". " + tit.join(". ") : "");
    html += '<td><button type="button" class="' + cls.join(" ") + '" data-dia="' + iso + '"' +
      ' aria-pressed="' + (iso === filtroDia ? "true" : "false") + '"' +
      (iso === hoy ? ' aria-current="date"' : "") +
      ' aria-label="' + escapa(etiqueta) + '"' +
      (tit.length ? ' title="' + escapa(tit.join(" · ")) + '"' : "") +
      ">" + d + "</button></td>";
    if ((hueco + d) % 7 === 0 && d !== dias) html += "</tr><tr>";
  }
  html += "</tr></table>" + leyendaMini();
  cont.innerHTML = html;
}

/* al pulsar un día del calendario se llevan a la vista las entradas de ese
   día (el calendario está arriba y la lista debajo, así que hay que bajar);
   si el día no cabe entero, se ve desde su principio */
function verLista() {
  var c = document.getElementById("listaDiario");
  if (!c) return;
  var y = c.getBoundingClientRect().top + window.pageYOffset - 76;
  window.scrollTo({ top: Math.max(y, 0), behavior: "smooth" });
}

document.getElementById("miniCal").addEventListener("click", function (e) {
  var m = e.target.closest("[data-mini]");
  if (m) {
    var paso = m.getAttribute("data-mini");
    miniMes += parseInt(paso, 10);
    if (miniMes < 0) { miniMes = 11; miniAnio--; }
    if (miniMes > 11) { miniMes = 0; miniAnio++; }
    pintarMini();
    var mismo = document.querySelector('#miniCal [data-mini="' + paso + '"]');
    if (mismo) mismo.focus();
    return;
  }
  var d = e.target.closest("[data-dia]");
  if (d) {
    filtroDia = d.getAttribute("data-dia");
    pintarDiario();
    var sel = document.querySelector('#miniCal [data-dia="' + filtroDia + '"]');
    if (sel) sel.focus();
    verLista();
  }
});

document.getElementById("listaDiario").addEventListener("click", async function (ev) {
  if (ev.target.closest("[data-quitar-filtro]")) {
    ev.preventDefault();
    filtroDia = null;
    pintarDiario();
    return;
  }
  var b = ev.target.closest("[data-borrar-ent]");
  if (!b) return;
  var i = parseInt(b.getAttribute("data-borrar-ent"), 10);
  if (!confirm("¿Borrar esta entrada del diario?")) return;
  DIARIO.splice(i, 1);
  try {
    var g = await put("/g/diario.json", JSON.stringify({ entradas: DIARIO }),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    pintarDiario();
  } catch (e) { alert("No se ha podido borrar: " + e.message); }
});

document.getElementById("fDiario").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var fecha = document.getElementById("dFecha").value || isoHoy();
  var texto = document.getElementById("dTexto").value.trim();
  if (!texto) { decir("eDiario", "Escribe algo antes de guardar.", "estado-mal"); return; }
  var hora = document.getElementById("dHora").value || "";
  var ets = document.getElementById("dEtiquetas").value.split(/[,;]/)
              .map(function (s) { return s.trim().replace(/^#/, ""); })
              .filter(Boolean).slice(0, 6);
  var reloj = new Date();
  var ts = fecha + " " + ("0" + reloj.getHours()).slice(-2) + ":" +
           ("0" + reloj.getMinutes()).slice(-2);
  DIARIO.unshift({ fecha: fecha, hora: hora, texto: texto, etiquetas: ets, ts: ts });
  DIARIO.sort(function (a, b) {
    if (a.fecha !== b.fecha) return a.fecha < b.fecha ? 1 : -1;
    return (a.ts || "") < (b.ts || "") ? 1 : -1;
  });
  decir("eDiario", "Guardando…", "estado-par");
  try {
    var g = await put("/g/diario.json", JSON.stringify({ entradas: DIARIO }),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eDiario", "Entrada guardada ✓", "estado-ok");
    document.getElementById("dTexto").value = "";
    document.getElementById("dEtiquetas").value = "";
    /* se queda viendo el día que acaba de escribirse (y el calendario, su mes) */
    filtroDia = fecha;
    var f = new Date(fecha + "T00:00:00");
    if (!isNaN(f)) { miniAnio = f.getFullYear(); miniMes = f.getMonth(); }
    pintarDiario();
  } catch (e) {
    decir("eDiario", "No se ha podido guardar: " + e.message, "estado-mal");
  }
});

/* la hora es el periodo de clase de ese día: sólo se ofrecen las horas en
   las que hay clase (según el horario individual) y se avisa si es festivo
   o fin de semana */
function pintarHora() {
  var sel = document.getElementById("dHora");
  if (!sel) return;
  var fecha = document.getElementById("dFecha").value;
  var previa = sel.value;
  var opciones = [];
  var d = fecha ? new Date(fecha + "T00:00:00") : null;
  if (!fecha || !d || isNaN(d)) {
    opciones.push(["", "Elige una fecha"]);
  } else {
    var dow = d.getDay();
    var fest = (MAPA[fecha] || []).filter(function (m) { return m.tipo === "festivo"; });
    if (fest.length) {
      opciones.push(["", "Sin clase: " + fest[0].texto]);
    } else if (dow === 0 || dow === 6) {
      opciones.push(["", dow === 6 ? "Sábado: sin clase" : "Domingo: sin clase"]);
    } else {
      var clases = HORARIO[String(dow - 1)] || [];
      if (!clases.length) opciones.push(["", "Ese día no tienes clase"]);
      clases.forEach(function (c) {
        var et = c[1] + "ª hora (" + c[0] + ") — " + c[2];
        opciones.push([et, et]);
      });
    }
  }
  sel.innerHTML = opciones.map(function (o) {
    return '<option value="' + escapa(o[0]) + '">' + escapa(o[1]) + "</option>";
  }).join("");
  if (previa && opciones.some(function (o) { return o[0] === previa; })) sel.value = previa;
}

document.getElementById("dFecha").addEventListener("change", pintarHora);
if (!document.getElementById("dFecha").value) {
  document.getElementById("dFecha").value = isoHoy();
}
pintarHora();

/* ---- descarga del diario en formato jrnl ----
   Es el mismo formato en el que guarda jrnl su journal.txt:
       [2026-12-11 03:20 PM] Título de la entrada @etiqueta
       cuerpo de la entrada
   Se lee igual que un diario de jrnl y se puede importar con
   `jrnl --import --file diario-clase-XXXX.txt`. */
function relojJrnl(ts) {
  var m = /^(\\d{4}-\\d{2}-\\d{2}) (\\d{2}):(\\d{2})$/.exec(ts || "");
  if (!m) return null;
  var h = parseInt(m[2], 10);
  var h12 = h % 12;
  if (h12 === 0) h12 = 12;
  return m[1] + " " + ("0" + h12).slice(-2) + ":" + m[3] + ":00" +
         (h < 12 ? " AM" : " PM");
}

/* sello de la entrada para el fichero jrnl: el de escritura (ts); si no lo
   trae (entradas antiguas), la hora del reloj; y si no, 9:00 de su fecha */
function selloJrnl(e) {
  var s = relojJrnl(e.ts);
  if (s) return s;
  var m = /^(\\d{1,2}):(\\d{2})$/.exec(e.hora || "");
  if (m) return relojJrnl(e.fecha + " " + ("0" + m[1]).slice(-2) + ":" + m[2]);
  return e.fecha + " 09:00:00 AM";
}

function textoJrnl() {
  var lista = DIARIO.slice().sort(function (a, b) {
    var x = a.ts || a.fecha, y = b.ts || b.fecha;
    return x < y ? -1 : x > y ? 1 : 0;
  });
  return lista.map(function (e) {
    var lineas = String(e.texto || "").replace(/\\r/g, "").split("\\n");
    while (lineas.length && !lineas[0].trim()) lineas.shift();
    while (lineas.length && !lineas[lineas.length - 1].trim()) lineas.pop();
    var cab = "[" + selloJrnl(e) + "] " + (lineas.shift() || "");
    var tags = (e.etiquetas || []).map(function (t) {
      return "@" + String(t).trim().replace(/^#+/, "");
    }).filter(Boolean).join(" ");
    if (tags) cab += " " + tags;
    return [cab].concat(lineas).join("\\n");
  }).join("\\n\\n");
}

document.getElementById("bDescargarDiario").addEventListener("click", function () {
  if (!DIARIO.length) {
    decir("eDescarga", "Todav&iacute;a no hay entradas.", "estado-mal");
    return;
  }
  try {
    var d = new Date();
    var nombre = "diario-clase-" + d.getFullYear() +
                 ("0" + (d.getMonth() + 1)).slice(-2) +
                 ("0" + d.getDate()).slice(-2) + ".txt";
    var blob = new Blob([textoJrnl() + "\\n"], { type: "text/plain;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = nombre;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    decir("eDescarga", "Descargado ✓", "estado-ok");
  } catch (e) {
    decir("eDescarga", "No se ha podido descargar: " + e.message, "estado-mal");
  }
});

/* ---------- pestaña: correo recibido ---------- */
var BUZON = [];
var BUZON_ERROR = "";
try {
  var _bz = JSON.parse(document.getElementById("datosBuzon").textContent);
  if (_bz && Array.isArray(_bz.mensajes)) {
    BUZON = _bz.mensajes;
    BUZON_ERROR = _bz.error || "";
  }
} catch (e) {}

function pintarBuzon() {
  var cont = document.getElementById("listaBuzon");
  if (!cont) return;
  var html = "";
  if (BUZON_ERROR) {
    html += '<div class="aviso"><b>No se ha podido comprobar el buz&oacute;n:</b> ' +
            escapa(BUZON_ERROR) + '<br>Se vuelve a intentar solo en unos minutos.</div>';
  }
  if (!BUZON.length) {
    html += '<p class="ayuda">Todav&iacute;a no hay correos guardados (o todav&iacute;a ' +
            'no se ha podido conectar con el buz&oacute;n).</p>';
  }
  BUZON.forEach(function (m, i) {
    var adj = (m.adjuntos || []).length
      ? '<p class="ayuda" style="margin:6px 0 0">Adjuntos: ' +
        m.adjuntos.map(function (a) { return escapa(a); }).join(", ") + "</p>"
      : "";
    var nota = m.nota ? '<p class="ayuda" style="margin:6px 0 0">' + escapa(m.nota) + "</p>" : "";
    html += '<details class="correo' + (m.leido ? "" : " nuevo") + '">' +
      "<summary>" +
        '<span class="c-de">' + escapa(m.de || m.correo || "(sin remitente)") + "</span>" +
        '<span class="c-fh">' + escapa(m.fecha || "") + "</span>" +
        '<span class="c-as">' + escapa(m.asunto || "(sin asunto)") + "</span>" +
      "</summary>" +
      '<div class="c-cab">De: ' + escapa(m.de || "") +
        (m.correo ? " &lt;" + escapa(m.correo) + "&gt;" : "") +
        (m.correo ? ' &middot; <a href="mailto:' + encodeURIComponent(m.correo) +
          "?subject=" + encodeURIComponent("Re: " + (m.asunto || "")) + '">Responder</a>' : "") +
      "</div>" +
      '<div class="c-cuerpo">' + escapa(m.cuerpo || "(sin texto: revisa los adjuntos)") + "</div>" +
      adj + nota +
      "</details>";
  });
  cont.innerHTML = html;
}
pintarBuzon();
var bBuzon = document.getElementById("bActualizarBuzon");
if (bBuzon) bBuzon.addEventListener("click", function () { location.reload(); });

/* arranque: se refrescan los datos desde el servidor para que no se pierda
   nada si se guardan dos cosas seguidas sin recargar la página */
function refrescar(url, aplicar) {
  fetch(url, { headers: { "X-Aviso-Token": TOK }, cache: "no-store" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) { if (d) aplicar(d); })
    .catch(function () {});
}
(function () {
  var hoy = new Date();
  miniAnio = hoy.getFullYear();
  miniMes = hoy.getMonth();
  if (document.getElementById("fEvento")) {
    pintarEventos();
    refrescar("/g/calendario.json", function (d) {
      if (Array.isArray(d.eventos)) { CALENDARIO = d.eventos; pintarEventos(); }
    });
  }
  if (document.getElementById("fDiario")) {
    filtroDia = isoHoy();               /* por defecto sólo se ve el día de hoy */
    pintarDiario();
    refrescar("/g/diario.json", function (d) {
      if (Array.isArray(d.entradas)) { DIARIO = conSello(d.entradas); pintarDiario(); }
    });
  }
})();
"""


def ultimo_envio_html():
    """Resumen del último correo enviado (o el aviso de que no hay ninguno)."""
    dato = leer_resultados()
    m = dato.get("resultados", {}).get(dato.get("ultimo", ""))
    if not isinstance(m, dict):
        return ('  <div class="aviso">Todav&iacute;a no se ha enviado ning&uacute;n '
                'correo desde este formulario.</div>')
    if m.get("error"):
        estado = '<span class="estado-mal">&#10008; No se ha podido enviar</span>'
        extra = '<p style="margin:6px 0 0">%s</p>' % esc(str(m["error"])[:300])
    elif m.get("enviados", 0) == m.get("total", 0):
        estado = '<span class="estado-ok">&#10004; Enviado a %d alumno%s</span>' % (
            m.get("enviados", 0), "" if m.get("enviados", 0) == 1 else "s")
        extra = ""
    else:
        estado = ('<span class="estado-par">Enviado a %d de %d</span>'
                  % (m.get("enviados", 0), m.get("total", 0)))
        extra = ""
    fallos = m.get("con_error") or []
    if fallos:
        extra = '<ul class="envios">' + "".join(
            "<li>%s &mdash; %s</li>" % (esc(f.get("correo", "")),
                                       esc(str(f.get("error", "error"))[:120]))
            for f in fallos) + "</ul>"
    adj = m.get("adjuntos") or []
    if adj:
        extra += ('<p style="margin:6px 0 0">Con adjuntos: %s</p>'
                  % esc(", ".join(str(a)[:80] for a in adj[:8])))
    return """  <div class="aviso">
    <b>%s</b> &mdash; %s
    <span style="color:#6b7785;font-size:15px">(env&iacute;o del %s)</span>
%s
  </div>""" % (esc(str(m.get("asunto", "Correo"))[:80]), estado,
               esc(str(m.get("cuando", ""))), extra)


def alumnos_html():
    """Casillas de los alumnos, agrupadas por curso, con el correo de cada uno."""
    grupos = {}
    for nombre, curso, correo in leer_csv_alumnos():
        grupos.setdefault(curso or "Sin curso", []).append((nombre, correo))
    if not grupos:
        return ('  <div class="aviso">No hay ning&uacute;n alumno en el listado. '
                'Ed&iacute;talo en el apartado siguiente.</div>')
    bloques = []
    for curso in sorted(grupos):
        filas = grupos[curso]
        bloques.append("""  <div class="grupo">
    <h3>%s <span class="cuenta-grupo">(%d)</span>
      <button type="button" class="btn btn-suave btn-mini"
              data-curso="%s" onclick="marcarCurso(this, true)" aria-label="Marcar todos los alumnos de %s">Marcar todos</button>
      <button type="button" class="btn btn-suave btn-mini"
              data-curso="%s" onclick="marcarCurso(this, false)" aria-label="Desmarcar a todos los alumnos de %s">Ninguno</button></h3>
    <div class="casillas">
%s
    </div>
  </div>""" % (esc(curso), len(filas), esc(curso), esc(curso), esc(curso),
               esc(curso), "\n".join(
                   '      <label><input type="checkbox" data-correo="%s" '
                   'data-curso="%s" data-nombre="%s"> %s</label>'
                   % (esc(correo), esc(curso), esc(nombre), esc(nombre))
                   for nombre, correo in filas)))
    return "\n".join(bloques)


def familias_html():
    """Casillas de las familias (padres y madres) de 1º de Grado Medio de
    Actividades Comerciales, con el alumno entre paréntesis."""
    filas = sorted(leer_familias(), key=lambda f: (f[0].lower(), f[1].lower()))
    if not filas:
        return ('  <div class="aviso">No hay ninguna familia en el listado. '
                'Ed&iacute;talo en el apartado de abajo.</div>')
    cuerpo = []
    for nombre, alumno, correo in filas:
        with_alumno = (" <span class=\"f-alumno\">(%s)</span>" % esc(alumno)
                       if alumno else "")
        cuerpo.append(
            '      <label><input type="checkbox" data-f-nombre="%s" '
            'data-f-correo="%s"> <b>%s</b>%s '
            '<span class="f-correo">%s</span></label>'
            % (esc(nombre), esc(correo), esc(nombre), with_alumno, esc(correo)))
    return """  <div class="grupo">
    <h3>Familias de 1&ordm; de Grado Medio de Actividades Comerciales
      <span class="cuenta-grupo">(%d)</span>
      <button type="button" class="btn btn-suave btn-mini"
              onclick="marcarFamilias(true)" aria-label="Marcar todas las familias">Marcar todas</button>
      <button type="button" class="btn btn-suave btn-mini"
              onclick="marcarFamilias(false)" aria-label="Desmarcar a todas las familias">Ninguna</button></h3>
    <div class="familias">
%s
    </div>
  </div>""" % (len(filas), "\n".join(cuerpo))


# La barra de pestañas de /gestion/, compartida con las páginas de Notas:
# así desde «Notas» se puede volver a avisos, correos, calendario… sin
# perder el menú. Con enlaces=True son <a> (allí no hay conmutador).
PESTANAS_GESTION = [
    ("avisos", "Avisos"),
    ("correo", "Correo a los alumnos"),
    ("familias", "Correo a las familias"),
    ("buzon", "Correo recibido"),
    ("calendario", "Calendario"),
    ("diario", "Diario de clase"),
]


def pestañas_gestion(actual=None, enlaces=False):
    """HTML de la barra de pestañas de gestión. `actual` es la clave de la
    pestaña marcada como activa (None en la propia página /gestion/)."""
    filas = []
    for clave, texto in PESTANAS_GESTION:
        clase = "pestana activa" if clave == actual else "pestana"
        if enlaces:
            filas.append('  <a class="%s" href="/gestion/?p=%s">%s</a>'
                         % (clase, clave, texto))
        else:
            filas.append('  <button type="button" class="%s" data-p="%s" aria-pressed="%s">%s</button>'
                         % (clase, clave, "true" if clave == actual else "false", texto))
    clase = "pestana activa" if actual == "notas" else "pestana"
    filas.append('  <a class="%s" href="/gestion/notas/"%s>Notas</a>'
                 % (clase, ' aria-current="page"' if actual == "notas" else ""))
    return ('<div class="pestanas" role="group" aria-label="Secciones">\n%s\n</div>'
            % "\n".join(filas))


def pagina_gestion(avisos, cuando):
    """El formulario: se genera aquí para que lleve el token embebido y el
    listado de alumnos actualizado. Nunca devuelve la contraseña SMTP."""
    try:
        with open(ALUMNOS_CSV, encoding="utf-8") as fh:
            csv_texto = fh.read().rstrip("\n")
    except Exception:
        csv_texto = "nombre,curso,correo"
    try:
        with open(FAMILIAS_CSV, encoding="utf-8") as fh:
            familias_csv_texto = fh.read().rstrip("\n")
    except Exception:
        familias_csv_texto = "nombre,alumno,correo"
    cfg = leer_smtp()
    calendario = leer_calendario()
    diario = leer_diario()
    buzon, buzon_error = leer_buzon()
    # los datos van dentro de la página (las pestañas de calendario y diario
    # los pinta con JavaScript); "<" se escapa para que no corte el script
    datos_buz = json.dumps({"mensajes": buzon, "error": buzon_error},
                           ensure_ascii=False).replace("<", "\\u003c")
    datos_cal = json.dumps({"eventos": calendario},
                           ensure_ascii=False).replace("<", "\\u003c")
    datos_dia = json.dumps({"entradas": diario},
                           ensure_ascii=False).replace("<", "\\u003c")
    datos_mar = json.dumps(MARCAS,
                           ensure_ascii=False).replace("<", "\\u003c")
    datos_hor = json.dumps({str(k): v for k, v in sorted(HORARIO.items())},
                           ensure_ascii=False).replace("<", "\\u003c")
    copia = ultimo_copia()
    avisos_html = []
    for a in reversed(avisos):
        avisos_html.append("""  <div class="aviso">
    <p class="aviso-cab"><b>%s</b> <span class="aviso-meta">&mdash;
    %s</span></p>
%s
  </div>""" % (esc(a["titulo"]), esc(a["fecha"]), cuerpo_html(a["cuerpo"])))
    if not avisos_html:
        avisos_html.append('  <div class="aviso">Todav&iacute;a no hay avisos.</div>')

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gesti&oacute;n de avisos &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

@@NAV@@

<header class="cabecera">
  <h1>Gesti&oacute;n de avisos</h1>
  <p>Publica avisos y av&iacute;salos por correo &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; Gesti&oacute;n de avisos</p>

<div class="aviso">
  <b>Zona privada.</b> Esta p&aacute;gina est&aacute; protegida con usuario y
  contrase&ntilde;a: no la compartas. Los correos de los alumnos <b>no se publican
  en ning&uacute;n sitio</b>, s&oacute;lo se usan aqu&iacute; para enviar el correo.
  &Uacute;ltima actualizaci&oacute;n: <b>@@CUANDO@@</b> &middot; &Uacute;ltima copia de
  seguridad: <b>@@COPIA@@</b>.
</div>

@@PESTANAS@@

<section class="panel" id="p-avisos">

<h2>1 &middot; Publicar un aviso</h2>

<form id="fAviso" class="campo">
  <label for="titulo">T&iacute;tulo</label>
  <input type="text" id="titulo" maxlength="90" placeholder="Ej.: Cambio de horario del jueves">
  <label for="cuerpo" style="margin-top:10px">Texto del aviso</label>
  <textarea id="cuerpo" placeholder="Escribe aqu&iacute; el aviso. Se publica tal cual."></textarea>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Publicar aviso</button>
    <span id="eAviso" role="status" aria-live="polite"></span>
  </p>
</form>

<p class="ayuda" style="font-size:15px;color:#5b6770">El aviso sale en el recuadro de la
<a href="/">portada</a> y en la p&aacute;gina <a href="/avisos/">Avisos</a>. Si cambias
algo, guarda otra vez: se ense&ntilde;a la &uacute;ltima versi&oacute;n.</p>

<h2>Avisos publicados</h2>

@@AVISOS@@

</section>

<section class="panel" id="p-correo">

<h2>2 &middot; Enviar el aviso por correo</h2>

<form id="fCorreo">
  <fieldset class="campo">
    <legend>Alumnos que lo reciben (marca los que quieras)</legend>
    <p class="acciones-grupo">
      <button type="button" class="btn btn-suave" onclick="marcar(true)">Marcar todos</button>
      <button type="button" class="btn btn-suave" onclick="marcar(false)">Ninguno</button>
      <span class="cuenta-grupo" id="cuenta" aria-live="polite"></span>
    </p>
@@ALUMNOS@@
  </fieldset>
  <div class="dos">
    <div class="campo">
      <label for="asunto">Asunto</label>
      <input type="text" id="asunto" maxlength="120" placeholder="Aviso del profesor">
    </div>
  </div>
  <div class="campo">
    <label for="texto">Texto del correo</label>
    <textarea id="texto" placeholder="Puedes pegar aqu&iacute; el mismo texto del aviso."></textarea>
  </div>
  <div class="campo">
    <label for="adj">Adjuntos (opcional)</label>
    <input type="file" id="adj" multiple>
    <span id="adjAviso" class="ayuda" role="status" aria-live="polite"></span>
    <p class="ayuda">Hasta 5 archivos y 20 MB en total. Cada destinatario
    recibe su propio correo con los adjuntos; en la cola s&oacute;lo se
    guarda una copia.</p>
    <ul class="adjuntos" id="listaAdj"></ul>
  </div>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Enviar por correo</button>
    <span id="eCorreo" role="status" aria-live="polite"></span>
  </p>
  <ul class="envios" id="detalle" aria-label="Destinatarios con error"></ul>
</form>

<p class="ayuda" style="font-size:15px;color:#5b6770">El correo sale de la cuenta del
profesor, <b>uno a uno</b> (cada alumno recibe su propio mensaje, sin ver a los
dem&aacute;s). Llega en menos de un minuto: el formulario comprueba el resultado
hasta que el servidor responde.</p>

<h2>3 &middot; Listado de alumnos</h2>

<form id="fCsv" class="campo">
  <label for="csv">Nombre, curso y correo (una fila por alumno)</label>
  <textarea id="csv" style="font-family:'DejaVu Sans Mono',Consolas,monospace;font-size:14px;min-height:160px">@@CSV@@</textarea>
  <p class="ayuda">Este listado <b>no se publica</b>: est&aacute; guardado fuera de la
  web y s&oacute;lo lo t&uacute; y el servidor lo leen. A&ntilde;ade o borra filas y pulsa
  guardar.</p>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Guardar listado</button>
    <span id="eCsv" role="status" aria-live="polite"></span>
  </p>
</form>

<h2>4 &middot; Configuraci&oacute;n del correo</h2>

<form id="fSmtp">
  <div class="dos">
    <div class="campo">
      <label for="sHost">Servidor saliente</label>
      <input type="text" id="sHost" value="@@HOST@@">
    </div>
    <div class="campo">
      <label for="sPuerto">Puerto</label>
      <input type="number" id="sPuerto" value="@@PUERTO@@" min="1" max="65535">
    </div>
  </div>
  <div class="dos">
    <div class="campo">
      <label for="sUsuario">Usuario</label>
      <input type="text" id="sUsuario" value="@@USUARIO@@">
    </div>
    <div class="campo">
      <label for="sClave">Contrase&ntilde;a</label>
      <input type="password" id="sClave" value="" placeholder="Dejar en blanco para no cambiarla">
    </div>
  </div>
  <div class="dos">
    <div class="campo">
      <label for="sNombre">Nombre que aparece en el correo</label>
      <input type="text" id="sNombre" value="@@NOMBRE@@">
    </div>
    <div class="campo">
      <label for="sCorreo">Direcci&oacute;n que aparece como remitente</label>
      <input type="text" id="sCorreo" value="@@REMITENTE@@">
    </div>
  </div>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Guardar configuraci&oacute;n</button>
    <span id="eSmtp" role="status" aria-live="polite"></span>
  </p>
</form>

<h2>5 &middot; &Uacute;ltimo env&iacute;o</h2>

@@ULTIMO@@

</section>

<section class="panel" id="p-familias">

<h2>Correo a las familias</h2>

<p class="ayuda">Para escribir a los padres y madres de 1&ordm; de Grado Medio de
Actividades Comerciales. El nombre del alumno va entre par&eacute;ntesis junto al de la
persona que recibe el correo, para que sepas a qui&eacute;n se lo mandas. Sale de la
cuenta del profesor y <b>uno a uno</b>: cada familia recibe su propio mensaje y no
ve a las dem&aacute;s. Las direcciones salen de la hoja de comprobaci&oacute;n de datos del
centro; si alguna falta o est&aacute; mal, a&ntilde;&aacute;dela en el listado de abajo.</p>

<form id="fFamilias">
  <fieldset class="campo">
    <legend>Familias que lo reciben (marca las que quieras)</legend>
    <p class="acciones-grupo">
      <span class="cuenta-grupo" id="cuentaFamilias" aria-live="polite"></span>
    </p>
@@FAMILIAS@@
  </fieldset>
  <div class="campo">
    <label for="asuntoF">Asunto</label>
    <input type="text" id="asuntoF" maxlength="120" placeholder="Aviso a las familias">
  </div>
  <div class="campo">
    <label for="textoF">Texto del correo</label>
    <textarea id="textoF" placeholder="Buenos d&iacute;as: ..."></textarea>
  </div>
  <div class="campo">
    <label for="adjF">Adjuntos (opcional)</label>
    <input type="file" id="adjF" multiple>
    <span id="adjFAviso" class="ayuda" role="status" aria-live="polite"></span>
    <p class="ayuda">Hasta 5 archivos y 20 MB en total. Cada familia recibe
    su propio correo con los adjuntos.</p>
    <ul class="adjuntos" id="listaAdjF"></ul>
  </div>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Enviar por correo</button>
    <span id="eFamilias" role="status" aria-live="polite"></span>
  </p>
  <ul class="envios" id="detalleFamilias" aria-label="Destinatarios con error"></ul>
</form>

<h2>Listado de familias</h2>

<form id="fFamiliasCsv" class="campo">
  <label for="csvFamilias">Nombre, alumno y correo (una fila por familia)</label>
  <textarea id="csvFamilias" style="font-family:'DejaVu Sans Mono',Consolas,monospace;font-size:14px;min-height:160px">@@FAMILIASCSV@@</textarea>
  <p class="ayuda">Este listado <b>no se publica</b>: est&aacute; guardado fuera de la web
  y s&oacute;lo lo t&uacute; y el servidor lo leen. Los hermanos comparten fila, con los dos
  nombres en la misma columna. A&ntilde;ade o borra filas y pulsa guardar.</p>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Guardar listado</button>
    <span id="eFamiliasCsv" role="status" aria-live="polite"></span>
  </p>
</form>

</section>

<section class="panel" id="p-buzon">

<h2>Correo recibido</h2>

<p class="ayuda">Lo que llega a <b>represasd@colegiovigo.com</b>, la cuenta
desde la que salen todos los correos: las respuestas de los alumnos y de las
familias. Se comprueba solo cada 3 minutos y s&oacute;lo se guardan los
&uacute;ltimos 25 correos. Aqu&iacute; no se marca nada como le&iacute;do ni se
borra nada del servidor de correo: es s&oacute;lo una copia para leer.</p>

<p style="margin:12px 0">
  <button type="button" class="btn btn-suave" id="bActualizarBuzon">Recargar la p&aacute;gina</button>
  <span id="eBuzon" class="ayuda">&Uacute;ltima comprobaci&oacute;n del buz&oacute;n: <b>@@BUZONHORA@@</b></span>
</p>

<div id="listaBuzon"></div>

</section>

<section class="panel" id="p-calendario">

<h2>Calendario de plazos</h2>

<p class="ayuda">Lo que a&ntilde;adas aqu&iacute; sale en la p&aacute;gina p&uacute;blica
<a href="/calendario/">Calendario</a> y en el men&uacute; de todas las p&aacute;ginas, con los
d&iacute;as que faltan para cada cosa. Se actualiza sola en menos de un minuto.</p>

<form id="fEvento" class="campo">
  <div class="dos">
    <div class="campo">
      <label for="evFecha">Fecha</label>
      <input type="date" id="evFecha">
    </div>
    <div class="campo">
      <label for="evTipo">Tipo</label>
      <select id="evTipo">
        <option value="entrega">Entrega</option>
        <option value="examen">Examen</option>
        <option value="clase">Clase</option>
        <option value="otro">Importante</option>
      </select>
    </div>
  </div>
  <div class="campo">
    <label for="evTitulo">T&iacute;tulo</label>
    <input type="text" id="evTitulo" maxlength="140" placeholder="Ej.: Ejercicio 5 &mdash; entrega">
  </div>
  <div class="campo">
    <label for="evDetalle">Detalle (opcional)</label>
    <input type="text" id="evDetalle" maxlength="300"
           placeholder="Ej.: antes de las 14:00, por FileZilla">
  </div>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">A&ntilde;adir al calendario</button>
    <span id="eEvento" role="status" aria-live="polite"></span>
  </p>
</form>

<h3>Todo lo que hay</h3>
<div id="listaEventos"></div>

</section>

<section class="panel" id="p-diario">

<h2>Diario de clase</h2>

<p class="ayuda">Tu cuaderno de notas: qu&eacute; se ha hecho cada d&iacute;a, dudas que han
surgido, incidencias. <b>S&oacute;lo lo ves t&uacute; aqu&iacute;</b>: no se publica en
ning&uacute;n sitio. El calendario marca con un aro los d&iacute;as con entradas y con
colores las marcas de las hojas del centro (festivos, evaluaciones, juntas, notas, FCT&hellip;),
con su leyenda debajo; pulsa un d&iacute;a para ver s&oacute;lo ese d&iacute;a.</p>

<div class="mini" id="miniCal"></div>

<div class="diario-lado">
  <div>
    <form id="fDiario" class="campo">
      <div class="dos">
        <div class="campo">
          <label for="dFecha">Fecha</label>
          <input type="date" id="dFecha">
        </div>
        <div class="campo">
          <label for="dHora">Hora</label>
          <select id="dHora"></select>
          <p class="ayuda">S&oacute;lo aparecen las horas en las que tienes clase ese d&iacute;a.</p>
        </div>
      </div>
      <div class="campo">
        <label for="dTexto">Entrada</label>
        <textarea id="dTexto" placeholder="Hoy: ..."></textarea>
      </div>
      <div class="campo">
        <label for="dEtiquetas">Etiquetas (opcional, separadas por coma)</label>
        <input type="text" id="dEtiquetas" placeholder="1&ordm;GMAC, tema2, incidencia">
        <p class="ayuda">Se guardan con <code>#</code> delante, como en jrnl.</p>
      </div>
      <p style="margin:12px 0 0">
        <button type="submit" class="btn">Guardar entrada</button>
        <span id="eDiario" role="status" aria-live="polite"></span>
      </p>
    </form>
  </div>
  <div>
    <h3>Entradas</h3>
    <p class="ayuda" style="margin:0 0 12px">
      <button type="button" class="btn btn-suave" id="bDescargarDiario">Descargar diario (.txt)</button>
      <span id="eDescarga" role="status" aria-live="polite"></span>
    </p>
    <div id="listaDiario"></div>
  </div>
</div>

</section>

</main>

@@PIE@@

<script type="application/json" id="datosCalendario">@@CALENDARIO_JSON@@</script>
<script type="application/json" id="datosDiario">@@DIARIO_JSON@@</script>
<script type="application/json" id="datosBuzon">@@BUZON_JSON@@</script>

<script>
@@JSFORM@@
(function () {
  var c = document.getElementById("cuenta");
  var cf = document.getElementById("cuentaFamilias");
  function actualizar() {
    if (c) {
      var n = document.querySelectorAll('input[type=checkbox][data-correo]:checked').length;
      c.textContent = " · " + n + " marcado" + (n === 1 ? "" : "s");
    }
    if (cf) {
      var todos = document.querySelectorAll('input[type=checkbox][data-f-correo]').length;
      var m = document.querySelectorAll('input[type=checkbox][data-f-correo]:checked').length;
      cf.textContent = m + " de " + todos + " familia" + (todos === 1 ? "" : "s") +
                       " marcada" + (m === 1 ? "" : "s");
    }
  }
  document.addEventListener("change", function (e) {
    if (!e.target || !e.target.matches) return;
    if (e.target.matches('input[type=checkbox][data-correo],' +
                         'input[type=checkbox][data-f-correo]')) actualizar();
  });
  actualizar();
})();
</script>

</body>
</html>
"""
    pagina = (pagina.replace("@@PESTANAS@@", pestañas_gestion())
                    .replace("@@NAV@@", nav("/gestion/"))
                    .replace("@@CUANDO@@", cuando)
                    .replace("@@ALUMNOS@@", alumnos_html())
                    .replace("@@CSV@@", esc(csv_texto))
                    .replace("@@FAMILIAS@@", familias_html())
                    .replace("@@FAMILIASCSV@@", esc(familias_csv_texto))
                    .replace("@@HOST@@", esc(str(cfg["host"])))
                    .replace("@@PUERTO@@", esc(str(cfg["puerto"])))
                    .replace("@@USUARIO@@", esc(str(cfg["usuario"])))
                    .replace("@@NOMBRE@@", esc(str(cfg["remitente_nombre"])))
                    .replace("@@REMITENTE@@", esc(str(cfg["remitente_correo"])))
                    .replace("@@ULTIMO@@", ultimo_envio_html())
                    .replace("@@AVISOS@@", "\n".join(avisos_html))
                    .replace("@@CALENDARIO_JSON@@", datos_cal)
                    .replace("@@DIARIO_JSON@@", datos_dia)
                    .replace("@@BUZON_JSON@@", datos_buz)
                    .replace("@@BUZONHORA@@", esc(buzon_hora()))
                    .replace("@@COPIA@@", esc(copia))
                    .replace("@@JSFORM@@", JS_FORM)
                    .replace("@@MARCAS@@", datos_mar)
                    .replace("@@HORARIO@@", datos_hor)
                    .replace("@@TOKEN@@", leer_token())
                    .replace("@@PIE@@", pie("Gesti&oacute;n de avisos", cuando)))
    return escribir_si_cambia(PAGINA_GESTION, pagina)


# ---------------------------------------------------------------------
# Notas de los alumnos: una clase = un .json (lo escribe el navegador)
# = una página (la escribe este script). Tres trimestres por clase,
# notas con % de peso y nota final calculada.
# ---------------------------------------------------------------------


def slugificar(texto):
    """'1º Actividades Comerciales' -> '1-actividades-comerciales'."""
    t = re.sub(r"[^a-z0-9]+", "-", limpiar(texto).lower())
    return t.strip("-")[:60] or "clase"


def normalizar_clase(dato):
    """Deja la clase con el formato que usa la página: nombre, lista de
    alumnos sin duplicados y exactamente tres trimestres. Si algo no
    cuadra se ignora en vez de romper la página."""
    if not isinstance(dato, dict):
        return None
    clase = str(dato.get("clase", "")).strip()[:80]
    if not clase:
        return None
    alumnos, visto = [], set()
    for a in dato.get("alumnos", []) if isinstance(dato.get("alumnos"), list) else []:
        nombre = str(a).strip()[:80]
        if not nombre or nombre.lower() in visto:
            continue
        visto.add(nombre.lower())
        alumnos.append(nombre)
    tris = dato.get("trimestres")
    tris = tris if isinstance(tris, list) else []
    trimestres = []
    for i in range(3):
        t = tris[i] if i < len(tris) and isinstance(tris[i], dict) else {}
        pruebas, ids = [], set()
        for p in t.get("pruebas", []) if isinstance(t.get("pruebas"), list) else []:
            if not isinstance(p, dict):
                continue
            nombre = str(p.get("nombre", "")).strip()[:60]
            if not nombre:
                continue
            pid = str(p.get("id", "")).strip()[:40]
            if not pid or pid in ids:
                pid = "%s-%d" % (slugificar(nombre)[:30], len(pruebas))
            while pid in ids:
                pid += "x"
            ids.add(pid)
            try:
                peso = float(p.get("peso", 0) or 0)
            except (TypeError, ValueError):
                peso = 0.0
            pruebas.append({"id": pid, "nombre": nombre,
                            "peso": max(0.0, min(100.0, peso))})
        notas = {}
        crudo = t.get("notas")
        if isinstance(crudo, dict):
            for a in alumnos:
                fila = crudo.get(a)
                if not isinstance(fila, dict):
                    continue
                for pid, valor in fila.items():
                    if pid not in ids:
                        continue
                    try:
                        n = float(valor)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= n <= 10:
                        notas.setdefault(a, {})[pid] = n
        trimestres.append({"pruebas": pruebas, "notas": notas})
    return {"clase": clase, "alumnos": alumnos, "trimestres": trimestres}


def leer_clases_notas():
    """Todas las clases guardadas, ordenadas por nombre."""
    try:
        ficheros = sorted(f for f in os.listdir(NOTAS_DIR) if f.endswith(".json"))
    except Exception:
        return []
    clases = []
    for f in ficheros:
        c = normalizar_clase(leer_json(os.path.join(NOTAS_DIR, f), None))
        if c:
            c["slug"] = f[:-5]
            clases.append(c)
    clases.sort(key=lambda c: c["clase"].lower())
    return clases


def asegurar_dir_notas():
    """El directorio tiene que poder escribirlo nginx (www-data) para crear
    clases nuevas desde la página. Si ya está bien, no se toca nada."""
    try:
        if not os.path.isdir(NOTAS_DIR):
            os.makedirs(NOTAS_DIR, exist_ok=True)
        u = pwd.getpwnam("www-data")
        st = os.stat(NOTAS_DIR)
        if st.st_uid != u.pw_uid or (st.st_mode & 0o777) != 0o755:
            os.chown(NOTAS_DIR, u.pw_uid, u.pw_gid)
            os.chmod(NOTAS_DIR, 0o755)
    except Exception:
        pass


def sembrar_notas():
    """La primera vez crea las clases del listado (1º y 2º) con sus
    alumnos, para no partir de cero. Sólo pasa una vez: lo impide el
    fichero .sembrado (si borras una clase, no vuelve a salir)."""
    if os.path.exists(NOTAS_SEMBRADO):
        return False
    try:
        os.makedirs(NOTAS_DIR, exist_ok=True)
    except Exception:
        return False
    grupos = {}
    for nombre, curso, _correo in leer_csv_alumnos():
        grupos.setdefault(curso.strip(), []).append(nombre)
    for curso in sorted(grupos):
        ruta = os.path.join(NOTAS_DIR, slugificar(curso) + ".json")
        if os.path.exists(ruta):
            continue
        dato = {"clase": curso, "alumnos": grupos[curso],
                "trimestres": [{"pruebas": [], "notas": {}} for _ in range(3)]}
        # el dueño es www-data porque quien lo reescribe después es nginx
        escribir_si_cambia(ruta, json.dumps(dato, ensure_ascii=False, indent=1),
                           dueno="www-data")
    escribir_si_cambia(NOTAS_SEMBRADO,
                       datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                       dueno="www-data")
    return True


JS_NOTAS_INDICE = r"""
var TOK = "@@TOKEN@@";

function slug(t) {
  return String(t).toLowerCase().replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "").slice(0, 60) || "clase";
}
function decir(id, txt, clase) {
  var e = document.getElementById(id);
  if (!e) return;
  e.textContent = txt;
  e.className = clase || "";
}
async function put(url, cuerpo, tipo) {
  var h = { "X-Aviso-Token": TOK };
  if (tipo) h["Content-Type"] = tipo;
  return fetch(url, { method: "PUT", headers: h, body: cuerpo });
}
function vacio() { return { pruebas: [], notas: {} }; }

document.getElementById("fClase").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var nombre = document.getElementById("cNombre").value.trim();
  var lineas = document.getElementById("cAlumnos").value.split(/\r?\n/)
                 .map(function (s) { return s.trim(); }).filter(Boolean);
  if (!nombre) { decir("eClase", "Falta el nombre de la clase.", "estado-mal"); return; }
  var s = slug(nombre);
  var existentes = @@EXISTENTES@@;
  if (existentes.indexOf(s) >= 0) {
    decir("eClase", "Ya hay una clase con ese nombre.", "estado-mal");
    return;
  }
  decir("eClase", "Creando la clase…", "estado-par");
  var paquete = { clase: nombre, alumnos: lineas,
                  trimestres: [vacio(), vacio(), vacio()] };
  try {
    var g = await put("/g/notas/" + s + ".json", JSON.stringify(paquete),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
  } catch (e) {
    decir("eClase", "No se ha podido crear: " + e.message, "estado-mal");
    return;
  }
  decir("eClase", "Clase creada ✓ abriendo la página…", "estado-ok");
  var n = 0;
  var reloj = setInterval(function () {
    n++;
    fetch(s + ".html", { method: "HEAD", cache: "no-store" })
      .then(function (r) { if (r.ok) { clearInterval(reloj); location.href = s + ".html"; } })
      .catch(function () {});
    if (n >= 60) {
      clearInterval(reloj);
      decir("eClase", "La página aún no está: recarga dentro de un minuto.", "estado-mal");
    }
  }, 1000);
});
"""

JS_NOTAS = r"""
var TOK = "@@TOKEN@@";
var SLUG = "@@SLUG@@";
var TRI = 0;
var DATOS = { alumnos: [], trimestres: [] };
try {
  DATOS = JSON.parse(document.getElementById("datosNotas").textContent);
} catch (e) {}
while (DATOS.trimestres.length < 3) DATOS.trimestres.push({ pruebas: [], notas: {} });
DATOS.trimestres.forEach(function (t) {
  if (!t || typeof t !== "object") t = {};
  if (!Array.isArray(t.pruebas)) t.pruebas = [];
  if (!t.notas || typeof t.notas !== "object") t.notas = {};
});
if (!Array.isArray(DATOS.alumnos)) DATOS.alumnos = [];

var cont = document.getElementById("tablaNotas");

function decir(id, txt, clase) {
  var e = document.getElementById(id);
  if (!e) return;
  e.textContent = txt;
  e.className = clase || "";
}
async function put(url, cuerpo, tipo) {
  var h = { "X-Aviso-Token": TOK };
  if (tipo) h["Content-Type"] = tipo;
  return fetch(url, { method: "PUT", headers: h, body: cuerpo });
}
function esc(t) {
  return String(t == null ? "" : t).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function aNumero(v) {
  if (typeof v === "number") return isFinite(v) ? v : null;
  var s = String(v == null ? "" : v).trim().replace(",", ".");
  if (!s) return null;
  var n = parseFloat(s);
  return isFinite(n) ? n : null;
}
function fmt(n) {
  if (n == null || !isFinite(n)) return "";
  return (Math.round(n * 100) / 100).toString().replace(".", ",");
}
function tri() { return DATOS.trimestres[TRI]; }

/* nota final = suma(nota × peso) ÷ suma(pesos), sobre 10 */
function finalDe(alumno) {
  var t = tri(), suma = 0, pesos = 0;
  t.pruebas.forEach(function (p) {
    var peso = Number(p.peso) || 0;
    if (peso <= 0) return;
    var n = t.notas[alumno] ? t.notas[alumno][p.id] : undefined;
    if (n == null || n === "") return;
    suma += Number(n) * peso;
    pesos += peso;
  });
  return pesos > 0 ? suma / pesos : null;
}
function pintarFinal(j) {
  var c = document.getElementById("fin-" + j);
  if (!c) return;
  var n = finalDe(DATOS.alumnos[j]);
  c.textContent = fmt(n);
  c.className = "c-fin" + (n == null ? " vacia" : "");
}
function pintarTodosFinales() {
  DATOS.alumnos.forEach(function (_a, j) { pintarFinal(j); });
}
function pintarSuma() {
  var e = document.getElementById("sumaPesos");
  if (!e) return;
  var s = tri().pruebas.reduce(function (t, p) { return t + (Number(p.peso) || 0); }, 0);
  if (!tri().pruebas.length) {
    e.textContent = "Todavía no hay ninguna prueba en este trimestre.";
    e.className = "suma-pesos";
  } else if (s <= 0) {
    e.textContent = "Ninguna prueba tiene % de peso: la nota final no se puede calcular.";
    e.className = "suma-pesos mal";
  } else {
    e.textContent = "Los pesos de este trimestre suman " + fmt(s) + "%." +
      (Math.round(s) === 100 ? "" : " (no tiene por qué ser 100, pero conviene.)");
    e.className = "suma-pesos" + (Math.round(s) === 100 ? "" : " mal");
  }
}

function pintar() {
  var t = tri(), h = "";
  document.getElementById("titTrimestre").textContent = "Trimestre " + (TRI + 1);
  h += '<table class="notas"><caption class="sr-only">Notas del trimestre ' + (TRI + 1) +
       '</caption><thead><tr><th scope="col" class="c-alum"><span class="sr-only">Alumno</span></th>';
  t.pruebas.forEach(function (p, i) {
    h += '<th scope="col"><input class="i-pr" data-i="' + i + '" value="' + esc(p.nombre) +
         '" title="Nombre de la prueba" aria-label="Nombre de la prueba">' +
         '<button type="button" class="quitar" data-del-pr="' + i +
         '" title="Quitar esta prueba" aria-label="Quitar la prueba: ' + esc(p.nombre) +
         '">&times;</button></th>';
  });
  h += '<th scope="col" class="c-fin">Nota final</th></tr></thead><tbody>';

  h += '<tr class="f-peso"><th scope="row" class="c-alum">% peso</th>';
  t.pruebas.forEach(function (p, i) {
    h += '<td><input class="i-peso" data-i="' + i + '" type="number" min="0" max="100" ' +
         'step="1" value="' + (Number(p.peso) || 0) + '" ' +
         'title="% de peso de la prueba" aria-label="% de peso"></td>';
  });
  h += '<td class="c-fin"></td></tr>';

  if (!DATOS.alumnos.length) {
    h += '<tr><td class="c-alum" colspan="' + (t.pruebas.length + 2) +
         '" style="text-align:center;color:#5b6770">No hay ningún alumno: ' +
         'añádelo abajo.</td></tr>';
  }
  DATOS.alumnos.forEach(function (a, j) {
    h += '<tr><td class="c-alum"><input class="i-al" data-j="' + j + '" value="' +
         esc(a) + '" title="Nombre del alumno" aria-label="Nombre del alumno">' +
         '<button type="button" class="quitar" data-del-al="' + j +
         '" title="Quitar este alumno" aria-label="Quitar al alumno: ' + esc(a) +
         '">&times;</button></td>';
    t.pruebas.forEach(function (p, i) {
      var n = t.notas[a] ? t.notas[a][p.id] : undefined;
      h += '<td><input class="i-nota" data-j="' + j + '" data-i="' + i +
           '" inputmode="decimal" value="' + (n == null ? "" : fmt(n)) +
           '" title="Nota de ' + esc(a) + ' en ' + esc(p.nombre) +
           '" aria-label="Nota"></td>';
    });
    h += '<td class="c-fin" id="fin-' + j + '"></td></tr>';
  });
  h += "</tbody></table>";
  cont.innerHTML = h;
  pintarTodosFinales();
  pintarSuma();
}

async function guardar() {
  decir("eNotas", "Guardando…", "estado-par");
  try {
    var g = await put("/g/notas/" + SLUG + ".json", JSON.stringify(DATOS),
                      "application/json; charset=utf-8");
    if (!g.ok) throw new Error("HTTP " + g.status);
    decir("eNotas", "Guardado ✓ " + new Date().toLocaleTimeString("es-ES"),
          "estado-ok");
  } catch (e) {
    decir("eNotas", "No se ha podido guardar: " + e.message, "estado-mal");
  }
}
function nuevoId() {
  return "p" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

/* ---- cambios en la tabla ---- */
cont.addEventListener("input", function (ev) {
  var el = ev.target, t = tri();
  if (el.classList.contains("i-nota")) {
    var j = +el.getAttribute("data-j"), i = +el.getAttribute("data-i");
    var p = t.pruebas[i];
    if (!p) return;
    var v = aNumero(el.value);
    var alumno = DATOS.alumnos[j];
    if (alumno == null) return;
    if (!t.notas[alumno]) t.notas[alumno] = {};
    if (v == null || v < 0 || v > 10) delete t.notas[alumno][p.id];
    else t.notas[alumno][p.id] = v;
    pintarFinal(j);
  } else if (el.classList.contains("i-peso")) {
    var ip = +el.getAttribute("data-i"), pr = t.pruebas[ip];
    if (!pr) return;
    var pv = aNumero(el.value);
    pr.peso = pv == null ? 0 : Math.max(0, Math.min(100, pv));
    pintarTodosFinales();
    pintarSuma();
  }
});

cont.addEventListener("change", async function (ev) {
  var el = ev.target, t = tri();
  if (el.classList.contains("i-nota") || el.classList.contains("i-peso")) {
    await guardar();
    return;
  }
  if (el.classList.contains("i-pr")) {
    var i = +el.getAttribute("data-i"), p = t.pruebas[i];
    if (!p) return;
    var nombre = el.value.trim().slice(0, 60);
    if (!nombre) { el.value = p.nombre; return; }
    p.nombre = nombre;
    await guardar();
    return;
  }
  if (el.classList.contains("i-al")) {
    var j = +el.getAttribute("data-j"), viejo = DATOS.alumnos[j];
    var nuevo = el.value.trim().slice(0, 80);
    if (!nuevo) { el.value = viejo; return; }
    if (nuevo.toLowerCase() !== viejo.toLowerCase() &&
        DATOS.alumnos.some(function (a, k) {
          return k !== j && a.toLowerCase() === nuevo.toLowerCase();
        })) {
      alert("Ya hay un alumno con ese nombre.");
      el.value = viejo;
      return;
    }
    DATOS.alumnos[j] = nuevo;
    if (nuevo !== viejo) {
      DATOS.trimestres.forEach(function (tt) {
        if (tt.notas && tt.notas[viejo]) {
          tt.notas[nuevo] = tt.notas[viejo];
          delete tt.notas[viejo];
        }
      });
    }
    await guardar();
    return;
  }
});

cont.addEventListener("click", async function (ev) {
  var b = ev.target.closest("[data-del-pr]");
  var t = tri();
  if (b) {
    var i = +b.getAttribute("data-del-pr"), p = t.pruebas[i];
    if (!p) return;
    if (!confirm("¿Quitar la prueba «" + p.nombre + "» y sus notas?")) return;
    t.pruebas.splice(i, 1);
    Object.keys(t.notas).forEach(function (a) {
      if (t.notas[a]) delete t.notas[a][p.id];
    });
    pintar();
    await guardar();
    return;
  }
  b = ev.target.closest("[data-del-al]");
  if (b) {
    var j = +b.getAttribute("data-del-al"), alumno = DATOS.alumnos[j];
    if (alumno == null) return;
    if (!confirm("¿Quitar a " + alumno + " de la clase? Se borran sus notas.")) return;
    DATOS.alumnos.splice(j, 1);
    DATOS.trimestres.forEach(function (tt) { if (tt.notas) delete tt.notas[alumno]; });
    pintar();
    await guardar();
  }
});

/* ---- pestañas de trimestre (sólo las de arriba: la barra de gestión
   de arriba son enlaces a otras páginas) ---- */
document.querySelectorAll(".pestana[data-t]").forEach(function (b) {
  b.addEventListener("click", function () {
    TRI = +b.getAttribute("data-t") || 0;
    document.querySelectorAll(".pestana[data-t]").forEach(function (x) {
      x.classList.toggle("activa", x === b);
      x.setAttribute("aria-pressed", x === b ? "true" : "false");
    });
    pintar();
  });
});

/* ---- añadir ---- */
document.getElementById("fPrueba").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var nombre = document.getElementById("pNombre").value.trim().slice(0, 60);
  var peso = aNumero(document.getElementById("pPeso").value);
  if (!nombre) { decir("ePrueba", "Falta el nombre de la prueba.", "estado-mal"); return; }
  tri().pruebas.push({ id: nuevoId(), nombre: nombre,
                       peso: peso == null ? 0 : Math.max(0, Math.min(100, peso)) });
  document.getElementById("pNombre").value = "";
  document.getElementById("pPeso").value = "";
  decir("ePrueba", "Prueba añadida ✓", "estado-ok");
  pintar();
  await guardar();
});
document.getElementById("fAlumno").addEventListener("submit", async function (ev) {
  ev.preventDefault();
  var lineas = document.getElementById("aNombre").value.split(/\r?\n/)
                 .map(function (s) { return s.trim().slice(0, 80); }).filter(Boolean);
  if (!lineas.length) { decir("eAlumno", "Escribe al menos un nombre.", "estado-mal"); return; }
  var nuevos = 0, repetidos = 0;
  lineas.forEach(function (n) {
    if (DATOS.alumnos.some(function (a) { return a.toLowerCase() === n.toLowerCase(); })) {
      repetidos++;
      return;
    }
    DATOS.alumnos.push(n);
    nuevos++;
  });
  document.getElementById("aNombre").value = "";
  decir("eAlumno", nuevos + " alumno" + (nuevos === 1 ? "" : "s") + " añadido" +
        (nuevos === 1 ? "" : "s") + (repetidos ? " · " + repetidos + " ya estaba" : ""),
        nuevos ? "estado-ok" : "estado-mal");
  if (nuevos) { pintar(); await guardar(); }
});

/* ---- exportar a CSV ---- */
function celda(v) {
  var s = String(v == null ? "" : v);
  return /[;"\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}
function descargarCsv(nombre, lineas) {
  var texto = "\ufeff" + lineas.join("\r\n");
  var a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([texto], { type: "text/csv;charset=utf-8;" }));
  a.download = nombre;
  document.body.appendChild(a);
  a.click();
  setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
}
function csvDe(tri_, titulo) {
  var lineas = [];
  if (titulo) lineas.push(["Trimestre " + (DATOS.trimestres.indexOf(tri_) + 1)].join(";"));
  var cab = ["Alumno"];
  tri_.pruebas.forEach(function (p) {
    cab.push(p.nombre + " (" + fmt(p.peso) + "%)");
  });
  cab.push("Nota final");
  lineas.push(cab.map(celda).join(";"));
  DATOS.alumnos.forEach(function (a) {
    var fila = [a];
    tri_.pruebas.forEach(function (p) {
      var n = tri_.notas[a] ? tri_.notas[a][p.id] : undefined;
      fila.push(n == null ? "" : fmt(n));
    });
    fila.push(fmt(finalDe(a)));
    lineas.push(fila.map(celda).join(";"));
  });
  return lineas;
}
document.getElementById("bCsvTri").addEventListener("click", function () {
  var lineas = [["Notas", DATOS.clase || "", "Trimestre " + (TRI + 1)].join(";")];
  lineas = lineas.concat(csvDe(tri(), false));
  descargarCsv("notas-" + SLUG + "-t" + (TRI + 1) + ".csv", lineas);
});
document.getElementById("bCsvTodo").addEventListener("click", function () {
  var lineas = [["Notas", DATOS.clase || "", "Curso 2026-2027"].join(";")];
  DATOS.trimestres.forEach(function (t, i) {
    lineas.push("");
    lineas.push(["Trimestre " + (i + 1)].join(";"));
    lineas = lineas.concat(csvDe(t, false));
  });
  descargarCsv("notas-" + SLUG + ".csv", lineas);
});

pintar();
"""


def pagina_notas_indice(cuando, clases, existentes):
    """La lista de clases: /gestion/notas/index.html"""
    if clases:
        filas = []
        for c in clases:
            n = len(c["alumnos"])
            filas.append("""  <a class="clase" href="%s.html">
    <b>%s</b>
    <span>%d alumno%s &middot; 3 trimestres</span>
  </a>""" % (esc(c["slug"]), esc(c["clase"]), n, "" if n == 1 else "s"))
        bloques = '<div class="clases">\n%s\n</div>' % "\n".join(filas)
    else:
        bloques = ('  <div class="aviso">Todav&iacute;a no hay ninguna clase. '
                   'Crea la primera abajo.</div>')

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Notas de los alumnos &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

@@NAV@@

<header class="cabecera">
  <h1>Notas de los alumnos</h1>
  <p>Listas por clase &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; <a href="/gestion/">Gesti&oacute;n</a>
&rsaquo; Notas</p>

@@PESTANAS@@

<div class="aviso">
  <b>Zona privada.</b> Las notas no se publican en ning&uacute;n sitio: s&oacute;lo se
  guardan en este servidor y se ven con usuario y contrase&ntilde;a. &Uacute;ltima
  generaci&oacute;n: <b>@@CUANDO@@</b>.
</div>

<h2>Clases</h2>

@@CLASES@@

<h2>Crear una clase</h2>

<form id="fClase" class="campo">
  <label for="cNombre">Nombre de la clase</label>
  <input type="text" id="cNombre" maxlength="80" placeholder="Ej.: 2&ordm; GMAC &mdash; Matem&aacute;ticas">
  <label for="cAlumnos" style="margin-top:10px">Alumnos (uno por l&iacute;nea, si son varios)</label>
  <textarea id="cAlumnos" style="min-height:110px" placeholder="Nombre Apellido&#10;Otro Nombre&#10;..."></textarea>
  <p style="margin:12px 0 0">
    <button type="submit" class="btn">Crear la clase</button>
    <span id="eClase" role="status" aria-live="polite"></span>
  </p>
</form>

<div class="consejo">
  <b>C&oacute;mo funciona:</b> cada clase es una p&aacute;gina aparte con sus alumnos y sus
  tres trimestres. Dentro puedes a&ntilde;adir las pruebas que quieras (cada una con su
  % de peso), poner las notas y bajar el resultado a un <b>CSV</b> para verlo en la
  hoja de c&aacute;lculo. Las clases de <b>1&ordm;</b> y <b>2&ordm;</b> ya est&aacute;n
  creadas con los alumnos del listado.
</div>

</main>

@@PIE@@

<script>
@@JSINDICE@@
</script>

</body>
</html>
"""
    pagina = (pagina.replace("@@PESTANAS@@", pestañas_gestion("notas", enlaces=True))
                    .replace("@@JSINDICE@@", JS_NOTAS_INDICE)
                    .replace("@@NAV@@", nav("/gestion/"))
                    .replace("@@PIE@@", pie("Notas de los alumnos", cuando))
                    .replace("@@CUANDO@@", cuando)
                    .replace("@@CLASES@@", bloques)
                    .replace("@@EXISTENTES@@", json.dumps(existentes))
                    .replace("@@TOKEN@@", leer_token()))
    return escribir_si_cambia(os.path.join(NOTAS_SALIDA, "index.html"), pagina)


def pagina_notas_clase(c, cuando):
    """La página de una clase: /gestion/notas/<slug>.html"""
    datos = json.dumps({"clase": c["clase"], "alumnos": c["alumnos"],
                        "trimestres": c["trimestres"]},
                       ensure_ascii=False).replace("<", "\\u003c")
    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@@NOMBRECLASE@@ &mdash; Notas &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

@@NAV@@

<header class="cabecera">
  <h1>Notas &mdash; @@NOMBRECLASE@@</h1>
  <p>Tres trimestres con notas y nota final &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; <a href="/gestion/">Gesti&oacute;n</a>
&rsaquo; <a href="/gestion/notas/">Notas</a> &rsaquo; @@NOMBRECLASE@@</p>

@@PESTANAS@@

<div class="aviso">
  <b>Zona privada.</b> Las notas s&oacute;lo se guardan en este servidor. Cada cambio se
  guarda solo, sin bot&oacute;n: escribe la nota y ya est&aacute; (arriba sale
  <i>Guardado</i>). &Uacute;ltima generaci&oacute;n de la p&aacute;gina: <b>@@CUANDO@@</b>.
</div>

<div class="pestanas" role="group" aria-label="Trimestres">
  <button type="button" class="pestana activa" data-t="0" aria-pressed="true">Trimestre 1</button>
  <button type="button" class="pestana" data-t="1" aria-pressed="false">Trimestre 2</button>
  <button type="button" class="pestana" data-t="2" aria-pressed="false">Trimestre 3</button>
</div>

<section class="panel activa" id="p-tri">

<h2 id="titTrimestre">Trimestre 1</h2>

<p class="ayuda">La primera fila es el <b>% de peso</b> de cada prueba. La <b>Nota final</b>
de cada alumno se calcula sola: suma de (nota &times; peso) dividida entre la suma de los
pesos, <b>sobre 10</b>. Las casillas vac&iacute;as no cuentan.</p>

<div class="barra-notas">
  <button type="button" class="btn btn-suave" id="bCsvTri">CSV de este trimestre</button>
  <button type="button" class="btn btn-suave" id="bCsvTodo">CSV de los 3 trimestres</button>
  <span id="eNotas" class="ayuda" role="status" aria-live="polite">&Uacute;ltima generaci&oacute;n: @@CUANDO@@</span>
</div>

<div class="tabla-notas" id="tablaNotas"></div>

<p class="suma-pesos" id="sumaPesos" aria-live="polite"></p>

<h2>A&ntilde;adir</h2>

<form id="fPrueba" class="campo">
  <div class="dos">
    <div class="campo">
      <label for="pNombre">Prueba nueva (al trimestre que est&aacute;s viendo)</label>
      <input type="text" id="pNombre" maxlength="60" placeholder="Ej.: Examen tema 3">
    </div>
    <div class="campo">
      <label for="pPeso">Peso de la prueba (%)</label>
      <input type="number" id="pPeso" min="0" max="100" step="1" placeholder="% de peso">
    </div>
  </div>
  <p style="margin:10px 0 0">
    <button type="submit" class="btn">A&ntilde;adir prueba</button>
    <span id="ePrueba" class="ayuda" role="status" aria-live="polite"></span>
  </p>
</form>

<form id="fAlumno" class="campo">
  <label for="aNombre">Alumno nuevo (uno por l&iacute;nea si son varios)</label>
  <textarea id="aNombre" style="min-height:80px" placeholder="Nombre Apellido"></textarea>
  <p style="margin:10px 0 0">
    <button type="submit" class="btn">A&ntilde;adir alumno</button>
    <span id="eAlumno" class="ayuda" role="status" aria-live="polite"></span>
  </p>
</form>

<div class="consejo">
  <b>C&oacute;mo se usa:</b> el % de peso se pone una vez por columna; debajo, cada casilla
  es la nota de ese alumno en esa prueba (de 0 a 10, con coma o con punto). Para cambiar el
  nombre de un alumno o de una prueba, haz clic y teclea: <b>las notas le siguen</b>. Para
  quitar una columna o a un alumno, pulsa la <span style="color:#c0392b">&times;</span> de su
  cabecera. Los <b>CSV</b> salen con punto y coma, listos para abrir en la hoja de c&aacute;lculo.
</div>

</section>

</main>

@@PIE@@

<script type="application/json" id="datosNotas">@@DATOS@@</script>

<script>
@@JSNOTAS@@
</script>

</body>
</html>
"""
    pagina = (pagina.replace("@@PESTANAS@@", pestañas_gestion("notas", enlaces=True))
                    .replace("@@JSNOTAS@@", JS_NOTAS)
                    .replace("@@NAV@@", nav("/gestion/"))
                    .replace("@@PIE@@", pie("Notas de los alumnos", cuando))
                    .replace("@@CUANDO@@", cuando)
                    .replace("@@NOMBRECLASE@@", esc(c["clase"]))
                    .replace("@@SLUG@@", json.dumps(c["slug"])[1:-1])
                    .replace("@@DATOS@@", datos)
                    .replace("@@TOKEN@@", leer_token()))
    return escribir_si_cambia(os.path.join(NOTAS_SALIDA, c["slug"] + ".html"),
                              pagina)


def pagina_notas(cuando):
    """Índice de clases + una página por clase. Devuelve lo que ha escrito."""
    asegurar_dir_notas()
    sembrar_notas()
    clases = leer_clases_notas()
    escritos = []
    if pagina_notas_indice(cuando, clases, [c["slug"] for c in clases]):
        escritos.append("gestion/notas/index.html")
    for c in clases:
        if pagina_notas_clase(c, cuando):
            escritos.append("gestion/notas/%s.html" % c["slug"])
    # si se borra una clase (a mano, en el servidor), su página vieja no
    # debe seguir abriendose
    try:
        vivos = set(c["slug"] for c in clases)
        for f in sorted(os.listdir(NOTAS_SALIDA)):
            if f.endswith(".html") and f != "index.html" and f[:-5] not in vivos:
                os.remove(os.path.join(NOTAS_SALIDA, f))
                escritos.append("gestion/notas/%s (borrada)" % f)
    except Exception:
        pass
    return escritos


# ---------------------------------------------------------------------
# Calendario de plazos (/calendario/) y listado con buscador (/listado/)
# ---------------------------------------------------------------------


def _fecha_archivo(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")


def pagina_calendario(cuando):
    """Página pública con los próximos plazos y los que ya pasaron."""
    eventos = leer_calendario()
    hoy = datetime.date.today()
    proximos, pasados = [], []
    for e in eventos:
        d = dias_restantes(e["fecha"], hoy)
        if d is None:
            continue
        (proximos if d >= 0 else pasados).append((e, d))
    pasados.reverse()

    def tarjeta(e, d, pasado):
        if pasado:
            cuenta = '<span class="chip chip-otro">ya pas&oacute;</span>'
        elif d == 0:
            cuenta = '<span class="chip chip-otro cuenta-hoy">hoy</span>'
        elif d == 1:
            cuenta = '<span class="chip chip-otro">ma&ntilde;ana</span>'
        else:
            cuenta = ('<span class="cuenta">faltan <b>%d</b> d&iacute;as</span>' % d
                      if d < 30 else
                      '<span class="cuenta">faltan <b>%d</b> d&iacute;as (%s)</span>'
                      % (d, fecha_larga(e["fecha"])))
        try:
            f = datetime.datetime.strptime(e["fecha"], "%Y-%m-%d")
            dia, mes = "%d" % f.day, ["ene", "feb", "mar", "abr", "may", "jun",
                                      "jul", "ago", "sep", "oct", "nov", "dic"][f.month - 1]
            dia_semana = fecha_larga(e["fecha"])
        except ValueError:
            dia, mes, dia_semana = e["fecha"], "", ""
        detalle = ('<p>%s</p>' % esc(e["detalle"])) if e["detalle"] else ""
        return """  <div class="ev-cal %s%s">
    <div class="fecha-cal"><b>%s</b><span>%s</span></div>
    <div class="info">
      <h3>%s<span class="chip chip-%s">%s</span></h3>
      <p class="cuenta-linea">%s</p>
      %s
      <p class="carpeta-gris">%s</p>
    </div>
  </div>""" % (e["tipo"], " pasado" if pasado else "", dia, mes,
               esc(e["titulo"]), e["tipo"], NOMBRE_TIPO[e["tipo"]],
               cuenta, detalle, dia_semana)

    if proximos:
        prox_html = "\n".join(tarjeta(e, d, False) for e, d in proximos)
    else:
        prox_html = """  <div class="aviso">Todav&iacute;a no hay nada pr&oacute;ximo en el
  calendario. Cuando el profesor a&ntilde;ada plazos, aparecer&aacute;n aqu&iacute;.</div>"""

    pas_html = ""
    if pasados:
        ver = pasados[:20]
        pas_html = ('  <h2>Ya pasaron</h2>\n' +
                    "\n".join(tarjeta(e, d, True) for e, d in ver))
        if len(pasados) > len(ver):
            pas_html += ('\n  <p class="carpeta-gris">y %d anteriores.</p>'
                         % (len(pasados) - len(ver)))

    semana = sum(1 for e, d in proximos if d <= 7)
    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Calendario &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

%s

<header class="cabecera">
  <h1>Calendario</h1>
  <p>Pr&oacute;ximas entregas, ex&aacute;menes y clases &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; Calendario</p>

<div class="aviso">
  <b>P&aacute;gina autom&aacute;tica.</b> Los plazos los pone el profesor desde
  <a href="/gestion/">Gesti&oacute;n</a> y esta p&aacute;gina se actualiza sola.
  &Uacute;ltima actualizaci&oacute;n: <b>%s</b>.
</div>

<div class="resumen">
  <div><b>%d</b><span>pr&oacute;ximos</span></div>
  <div><b>%d</b><span>esta semana</span></div>
  <div><b>%d</b><span>ya pasados</span></div>
</div>

  <h2>Pr&oacute;ximos</h2>

%s

%s

  <div class="consejo">
    <b>C&oacute;mo se lee:</b> el recuadro lleva la fecha a la izquierda, el t&iacute;tulo y
    debajo cu&aacute;ntos d&iacute;as faltan. Los <span class="chip chip-entrega">entregas</span>
    se entregan por FileZilla en tu carpeta; los <span class="chip chip-examen">ex&aacute;menes</span>
    se hacen en clase. Si falta alg&uacute;n plazo o hay un cambio, sale tambi&eacute;n en los
    <a href="/avisos/">avisos</a>.
  </div>

</main>

%s

</body>
</html>
""" % (nav("/calendario/"), cuando,
       len(proximos), semana, len(pasados), prox_html, pas_html,
       pie("Calendario", cuando))
    return escribir_si_cambia(PAGINA_CALENDARIO, pagina)


def pagina_listado(cuando):
    """Listado de todos los archivos del servidor, con buscador."""
    filas = []
    for base, dirs, archivos in os.walk(RAIZ):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rel = os.path.relpath(base, RAIZ)
        for a in sorted(archivos):
            if a.startswith(".") or ".bak-" in a:
                continue
            ruta = os.path.join(base, a)
            # este propio listado: si saliera en la tabla, cada escritura
            # cambiaría su fecha y se reescribiría sin parar
            if os.path.relpath(ruta, RAIZ) == "listado/index.html":
                continue
            try:
                st = os.stat(ruta)
            except OSError:
                continue
            ruta_rel = a if rel == "." else rel + "/" + a
            filas.append((ruta_rel, st.st_size, st.st_mtime))
    filas.sort(key=lambda f: f[0].lower())

    raices = sorted({f[0].split("/")[0] for f in filas if "/" in f[0]})
    atajos = "\n".join('      <button type="button" data-filtro="%s">%s</button>'
                       % (esc(r), esc(r)) for r in raices[:14])

    filas_html = []
    for ruta_rel, tam, mtime in filas:
        carpeta = os.path.dirname(ruta_rel) or "."
        # la página vive en /listado/ (que es /srv/actividad4eso/), así que
        # los ficheros de la raíz se sirven en / y el resto en /listado/...
        enlace = ("/listado/" + ruta_rel) if "/" in ruta_rel else ("/" + ruta_rel)
        filas_html.append(
            '      <tr data-buscar="%s"><td><a href="%s">%s</a></td>'
            '<td class="carpeta-gris">%s</td><td>%s</td><td>%s</td></tr>' % (
                esc(ruta_rel.lower()),
                urllib.parse.quote(enlace),
                esc(os.path.basename(ruta_rel)),
                esc(carpeta) if carpeta != "." else "&mdash;",
                tamano(tam), _fecha_archivo(mtime)))

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Listado de archivos &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

%s

<header class="cabecera">
  <h1>Listado de archivos</h1>
  <p>Todo lo que hay en el servidor &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; Listado</p>

<div class="aviso">
  <b>P&aacute;gina autom&aacute;tica.</b> Se genera sola cada minuto con todos los archivos
  del servidor; no se edita a mano. &Uacute;ltima actualizaci&oacute;n: <b>%s</b>.
</div>

<div class="buscador" role="search">
  <input type="search" id="q" placeholder="Busca por nombre, carpeta o extensi&oacute;n&hellip;"
         autocomplete="off" aria-label="Buscar archivos">
  <span class="cuenta" id="cuentaQ" aria-live="polite">%d archivos</span>
</div>

<div class="atajos">
%s
</div>

<table id="tabla">
  <caption class="sr-only">Listado de archivos del servidor</caption>
  <tr>
    <th scope="col" style="width:44%%">Archivo</th>
    <th scope="col" style="width:26%%">Carpeta</th>
    <th scope="col" style="width:12%%">Tama&ntilde;o</th>
    <th scope="col" style="width:18%%">Subido</th>
  </tr>
%s
</table>

<div class="sin-resultado" id="sinResultado">
  No hay ning&uacute;n archivo con ese texto. Prueba con otra palabra o pulsa
  <button type="button" class="atajos" style="border:0;background:none;color:#003362;
          text-decoration:underline;cursor:pointer;font-family:inherit;font-size:15px"
          id="limpiar">borrar la b&uacute;squeda</button>.
</div>

<div class="consejo">
  <b>C&oacute;mo se usa:</b> escribe en el recuadro de arriba y la tabla se va filtrando
  mientras escribes (por nombre, carpeta o extensi&oacute;n). Los botones de la derecha
  filtran por carpeta. Haz clic en el nombre del archivo para abrirlo o descargarlo.
  Para navegar carpeta a carpeta, sigue los enlaces.
</div>

</main>

%s

<script>
(function () {
  var q = document.getElementById("q");
  var filas = Array.prototype.slice.call(document.querySelectorAll("#tabla tbody tr, #tabla tr"));
  filas = filas.filter(function (t) { return t.hasAttribute("data-buscar"); });
  var cuenta = document.getElementById("cuentaQ");
  var sin = document.getElementById("sinResultado");
  function filtrar(texto) {
    var t = (texto || "").toLowerCase().trim();
    var n = 0;
    filas.forEach(function (f) {
      var visible = !t || f.getAttribute("data-buscar").indexOf(t) >= 0;
      f.classList.toggle("oculta", !visible);
      if (visible) n++;
    });
    cuenta.textContent = n + " de %d archivos";
    sin.style.display = (t && n === 0) ? "block" : "none";
  }
  q.addEventListener("input", function () { filtrar(q.value); });
  document.getElementById("limpiar").addEventListener("click", function () {
    q.value = ""; filtrar(""); q.focus();
  });
  document.querySelectorAll(".atajos button[data-filtro]").forEach(function (b) {
    b.addEventListener("click", function () {
      q.value = b.getAttribute("data-filtro"); filtrar(q.value);
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });
  filtrar("");
})();
</script>

</body>
</html>
""" % (nav("/listado/"), cuando,
       len(filas), atajos, "\n".join(filas_html), pie("Listado de archivos", cuando),
       len(filas))
    return escribir_si_cambia(PAGINA_LISTADO, pagina)


# ---------------------------------------------------------------------
# La cola de correo: cron cada minuto, smtplib, sin instalar nada
# ---------------------------------------------------------------------
def adjuntos_paquete(paquete):
    """Adjuntos del paquete (base64) ya decodificados: [(nombre, tipo, bytes)].

    Lo que no se pueda decodificar o pase de MAX_ADJ_BYTES se deja fuera:
    mejor un correo sin ese archivo que un correo que no llega."""
    lista = []
    for a in paquete.get("adjuntos", [])[:MAX_ADJ_N] if isinstance(paquete.get("adjuntos"), list) else []:
        if not isinstance(a, dict):
            continue
        nombre = str(a.get("nombre", "")).strip()[:120] or "adjunto"
        tipo = str(a.get("tipo", "")).strip()[:80] or "application/octet-stream"
        try:
            datos = base64.b64decode(str(a.get("datos", "")), validate=True)
        except Exception:
            continue
        if not datos or len(datos) > MAX_ADJ_BYTES:
            continue
        lista.append((nombre, tipo, datos))
    return lista


def construir_correo(paquete, correo, desde, nombre, adjuntos):
    """Monta el mensaje: texto plano y, si los hay, adjuntos (mixed)."""
    asunto = str(paquete.get("asunto", ""))[:200]
    cuerpo = str(paquete.get("cuerpo", ""))
    if adjuntos:
        msg = MIMEMultipart()
        msg.attach(MIMEText(cuerpo, "plain", "utf-8"))
        for nom, tipo, datos in adjuntos:
            if "/" not in tipo:
                tipo = "application/octet-stream"
            parte = MIMEBase(*tipo.split("/", 1))
            parte.set_payload(datos)
            encode_base64(parte)
            parte.add_header("Content-Disposition", "attachment", filename=nom)
            msg.attach(parte)
    else:
        msg = MIMEText(cuerpo, "plain", "utf-8")
    msg["Subject"] = asunto
    msg["From"] = formataddr((nombre, desde))
    msg["To"] = correo
    return msg


def enviar_correo(paquete, cfg):
    """Envía el paquete a cada destinatario por separado (privacidad).
    Devuelve el resumen que se publica en resultado.json."""
    asunto = str(paquete.get("asunto", ""))[:200]
    dests = []
    for d in paquete.get("destinatarios", []):
        if isinstance(d, str) and "@" in d and d not in dests:
            dests.append(d)
        elif isinstance(d, dict) and "@" in str(d.get("correo", "")):
            if d["correo"] not in dests:
                dests.append(d["correo"])
    desde = cfg.get("remitente_correo") or cfg.get("usuario") or ""
    nombre = cfg.get("remitente_nombre") or cfg.get("usuario") or "Profesor"
    adjuntos = adjuntos_paquete(paquete)
    enviados, con_error, error_conexion = 0, [], ""

    for correo in dests:
        msg = construir_correo(paquete, correo, desde, nombre, adjuntos)
        try:
            srv = smtplib.SMTP_SSL(cfg["host"], int(cfg.get("puerto", 465)),
                                   timeout=25)
        except Exception as exc:              # no se conecta: se reintenta
            error_conexion = str(exc)[:160]
            break
        try:
            if cfg.get("usuario"):
                srv.login(cfg["usuario"], str(cfg.get("contrasena", "")))
            srv.sendmail(desde, [correo], msg.as_string())
            enviados += 1
        except Exception as exc:
            if isinstance(exc, (smtplib.SMTPAuthenticationError,
                                smtplib.SMTPConnectError,
                                smtplib.SMTPServerDisconnected,
                                ConnectionError, OSError, TimeoutError)):
                # no es culpa del destinatario: no hay conexión o no entra
                error_conexion = str(exc)[:160]
                break
            con_error.append({"correo": correo, "error": str(exc)[:160]})
        finally:
            try:
                srv.quit()
            except Exception:
                pass

    if not dests:
        return {"total": 0, "enviados": 0, "con_error": [],
                "error": "El correo no tiene ningún destinatario.",
                "asunto": asunto, "adjuntos": [a[0] for a in adjuntos],
                "cuando": datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")}

    return {"total": len(dests), "enviados": enviados,
            "con_error": con_error, "error": error_conexion,
            "asunto": asunto, "adjuntos": [a[0] for a in adjuntos],
            "cuando": datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")}


def archivar_paquete(paquete, ruta, nombre):
    """Pasa el paquete a «enviados» sin los bytes de los adjuntos: el
    histórico sólo guarda los nombres, para que no llene la tarjeta."""
    if isinstance(paquete, dict) and paquete.get("adjuntos"):
        paquete["adjuntos"] = [{"nombre": str(a.get("nombre", ""))[:120],
                                "tipo": str(a.get("tipo", ""))[:80]}
                               for a in paquete["adjuntos"]
                               if isinstance(a, dict)]
        try:
            with open(ruta, "w", encoding="utf-8") as fh:
                json.dump(paquete, fh, ensure_ascii=False)
        except Exception:
            pass
    try:
        shutil.move(ruta, os.path.join(ENVIADOS, nombre))
    except Exception:
        try:
            os.remove(ruta)
        except Exception:
            pass


def procesar_cola():
    """Manda lo que haya en la cola y deja el resultado en resultado.json.
    Sólo escribe cuando algo ha cambiado."""
    try:
        os.makedirs(COLA, exist_ok=True)
        os.makedirs(ENVIADOS, exist_ok=True)
    except Exception:
        return False
    try:
        archivos = sorted(f for f in os.listdir(COLA) if f.endswith(".json"))
    except Exception:
        return False
    if not archivos:
        return False

    cfg = leer_smtp()
    dato = leer_resultados()
    resultados = dato.get("resultados", {})
    hubo = False

    for nombre in archivos:
        ruta = os.path.join(COLA, nombre)
        id_envio = nombre[:-5]
        try:
            with open(ruta, encoding="utf-8") as fh:
                paquete = json.load(fh)
            if not isinstance(paquete, dict):
                raise ValueError("formato")
        except Exception as exc:
            resultados[id_envio] = {"total": 0, "enviados": 0, "con_error": [],
                                    "error": "Paquete ilegible: %s" % str(exc)[:120],
                                    "asunto": "", "cuando": datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")}
            registrar("%s paquete ilegible (%s)" % (id_envio, exc))
            archivar_paquete(None, ruta, nombre)
            hubo = True
            continue

        if not cfg.get("host") or not cfg.get("contrasena"):
            res = {"total": 0, "enviados": 0, "con_error": [],
                   "error": "Falta la configuración del correo (apartado 4 del formulario).",
                   "asunto": str(paquete.get("asunto", ""))[:200],
                   "cuando": datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")}
            resultados[id_envio] = res
            registrar("%s sin configuración SMTP" % id_envio)
            archivar_paquete(paquete, ruta, nombre)
            hubo = True
            continue

        res = enviar_correo(paquete, cfg)
        resultados[id_envio] = res
        hubo = True

        if res["error"] and res["enviados"] == 0:
            # no se ha conectado: se guarda el intento y se vuelve a probar
            intentos = int(paquete.get("intentos", 0)) + 1
            if intentos < INTENTOS_MAX:
                paquete["intentos"] = intentos
                with open(ruta, "w", encoding="utf-8") as fh:
                    json.dump(paquete, fh, ensure_ascii=False)
                registrar("%s intento %d sin conexión: %s"
                          % (id_envio, intentos, res["error"]))
                continue
            registrar("%s se rinde tras %d intentos: %s"
                      % (id_envio, intentos, res["error"]))
        else:
            registrar("%s enviado a %d de %d (%s)"
                      % (id_envio, res["enviados"], res["total"], res["asunto"][:60]))

        try:
            archivar_paquete(paquete, ruta, nombre)
        except Exception:
            try:
                os.remove(ruta)
            except Exception:
                pass

    # se recuerdan sólo los últimos envíos
    if len(resultados) > MAX_ENVIOS_GUARDADOS:
        orden = sorted(resultados,
                       key=lambda k: resultados[k].get("cuando", ""),
                       reverse=True)
        for k in orden[MAX_ENVIOS_GUARDADOS:]:
            resultados.pop(k, None)

    dato["resultados"] = resultados
    dato["ultimo"] = id_envio
    dato["cuando"] = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    if escribir_resultados(dato):
        hubo = True

    # el histórico de paquetes ya enviados no debe crecer sin límite
    try:
        viejos = sorted(os.listdir(ENVIADOS))[:-MAX_ENVIOS_HIST]
        for v in viejos:
            os.remove(os.path.join(ENVIADOS, v))
    except Exception:
        pass

    return hubo


def analizar_carpeta(ruta):
    """Devuelve (nº archivos, bytes, timestamp último cambio, lista de .html)."""
    total, bytes_tot, ultimo, htmles = 0, 0, 0.0, []
    for base, dirs, archivos in os.walk(ruta):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for nombre in archivos:
            if nombre.startswith("."):
                continue
            ruta_f = os.path.join(base, nombre)
            try:
                st = os.stat(ruta_f)
            except OSError:
                continue
            total += 1
            bytes_tot += st.st_size
            ultimo = max(ultimo, st.st_mtime)
            if nombre.lower().endswith((".html", ".htm")):
                rel = limpiar(os.path.relpath(ruta_f, os.path.dirname(ruta)))
                htmles.append(rel)
    htmles.sort()
    return total, bytes_tot, ultimo, htmles


# ---------------------------------------------------------------------
# Registro de entregas
# ---------------------------------------------------------------------
def carpetas_alumno():
    """[(clave, ruta)] de las carpetas de alumnos que aparecen en la tabla."""
    out = []
    for _titulo, sub in GRUPOS:
        base = os.path.join(RAIZ, sub)
        if not os.path.isdir(base):
            continue
        for d in sorted(os.listdir(base)):
            ruta = os.path.join(base, d)
            if os.path.isdir(ruta) and not d.startswith("."):
                out.append(("%s/%s" % (sub, d), ruta))
    for d in sorted(os.listdir(RAIZ)):
        ruta = os.path.join(RAIZ, d)
        if d.startswith(PREFIJO_RAIZ) and os.path.isdir(ruta):
            out.append((d, ruta))
    return out


def estado_carpeta(ruta):
    """{archivo_relativo: (mtime, tamaño)} de una carpeta de alumno."""
    st = {}
    for base, dirs, archivos in os.walk(ruta):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for nombre in archivos:
            if nombre.startswith("."):
                continue
            f = os.path.join(base, nombre)
            try:
                s = os.stat(f)
            except OSError:
                continue
            st[os.path.relpath(f, ruta)] = (s.st_mtime, s.st_size)
    return st


def cargar_historial():
    try:
        with open(HISTORIAL, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("formato")
    except Exception:
        data = {}
    data.setdefault("estado", {})
    data.setdefault("eventos", [])
    return data


def guardar_historial(data):
    os.makedirs(os.path.dirname(HISTORIAL), exist_ok=True)
    tmp = HISTORIAL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, HISTORIAL)


def actualizar_historial():
    """Anota las subidas nuevas y devuelve {carpeta: [eventos]}.

    - archivo que no estaba  -> "nuevo"  (o "inicial" en la primera
      ejecución, para cargar de golpe lo que ya estaba subido)
    - archivo con otra fecha -> "modificado"  (reentrega)
    - archivo que desaparece -> "borrado"
    """
    try:
        data = cargar_historial()
        previo = data["estado"]
        eventos = data["eventos"]
        nuevo_estado = {}
        nuevos = []
        ahora = time.time()

        for clave, ruta in carpetas_alumno():
            actual = estado_carpeta(ruta)
            nuevo_estado[clave] = actual
            antes = previo.get(clave)
            if antes is not None:
                # el JSON devuelve listas; hay que comparar con tuplas
                antes = {k: tuple(v) for k, v in antes.items()}
            for rel in sorted(actual):
                mtime, tam = actual[rel]
                if antes is None:
                    tipo = "inicial"
                elif rel not in antes:
                    tipo = "nuevo"
                elif antes[rel] != (mtime, tam):
                    tipo = "modificado"
                else:
                    continue
                nuevos.append({"t": mtime, "carpeta": clave, "archivo": rel,
                               "tipo": tipo})
            if antes:
                for rel in sorted(set(antes) - set(actual)):
                    nuevos.append({"t": ahora, "carpeta": clave, "archivo": rel,
                                   "tipo": "borrado"})

        # carpetas enteras que han desaparecido
        for clave in sorted(set(previo) - set(nuevo_estado)):
            for rel in sorted(previo[clave]):
                nuevos.append({"t": ahora, "carpeta": clave, "archivo": rel,
                               "tipo": "borrado"})

        eventos.extend(nuevos)
        if len(eventos) > MAX_EVENTOS:
            del eventos[:-MAX_EVENTOS]
        data["estado"] = nuevo_estado
        # sólo se toca el disco si algo ha cambiado (el cron va a cada minuto)
        if nuevos:
            guardar_historial(data)

        por_carpeta = {}
        for e in eventos:
            por_carpeta.setdefault(e["carpeta"], []).append(e)
        return por_carpeta
    except Exception as exc:          # si el registro falla, la tabla
        print("[historial] %s" % exc)  # se sigue generando con lo último
        return {}


def fecha_corta(t):
    return datetime.datetime.fromtimestamp(t).strftime("%d/%m/%Y %H:%M")


MARGEN_ENTREGA = 30 * 60    # subidas con menos de 30 min = una sola entrega


def grupos_entregas(eventos, margen=MARGEN_ENTREGA):
    """Agrupa las subidas en entregas: lo que se sube seguido (menos de
    `margen` entre archivos) cuenta como una entrega, no varias.
    Devuelve los grupos en orden cronológico (del más antiguo al más nuevo).
    """
    subs = sorted((e for e in eventos if e["tipo"] != "borrado"),
                  key=lambda e: e["t"])
    grupos = []
    for e in subs:
        if grupos and e["t"] - grupos[-1][-1]["t"] <= margen:
            grupos[-1].append(e)
        else:
            grupos.append([e])
    return grupos


def rango_html(g):
    """Fecha de la entrega: una sola hora si fue un archivo,
    franja 10:33&ndash;10:56 si subió varios."""
    a = datetime.datetime.fromtimestamp(g[0]["t"])
    b = datetime.datetime.fromtimestamp(g[-1]["t"])
    if a.replace(second=0, microsecond=0) == b.replace(second=0, microsecond=0):
        return a.strftime("%d/%m/%Y %H:%M")
    if a.date() == b.date():
        return "%s&ndash;%s" % (a.strftime("%d/%m/%Y %H:%M"), b.strftime("%H:%M"))
    return "%s &ndash; %s" % (a.strftime("%d/%m/%Y %H:%M"),
                              b.strftime("%d/%m/%Y %H:%M"))


def fechas_html(eventos, ultimo):
    """Columna Entregas: todas las entregas, de la más reciente a la más
    antigua (la primera en negrita es la última, que es la que se comprueba)."""
    grupos = grupos_entregas(eventos)
    borrados = [e for e in eventos if e["tipo"] == "borrado"]
    if not grupos and not borrados:
        # sin registro todavía (o carpeta recién creada): al menos lo último
        return ('<span class="u">%s</span>' % fecha_corta(ultimo)) if ultimo \
            else '<span class="vacio">&mdash;</span>'
    partes = []
    if grupos:
        partes.append('<span class="n">%d %s</span>'
                      % (len(grupos), "entrega" if len(grupos) == 1 else "entregas"))
        for i, g in enumerate(list(reversed(grupos))[:3]):   # la más reciente arriba
            archivos = sorted({e["archivo"] for e in g})
            partes.append('<span class="%s" title="%s">%s</span>'
                          % ("u" if i == 0 else "a", esc(", ".join(archivos)),
                             rango_html(g)))
        ocultas = len(grupos) - min(len(grupos), 3)
        if ocultas > 0:
            partes.append('<span class="resto">&hellip; y %d anteriores</span>' % ocultas)
    if borrados:
        partes.append('<span class="borrado">%d borrado%s</span>'
                      % (len(borrados), "s" if len(borrados) > 1 else ""))
    return "<br>".join(partes)


def carpeta_html(nombre, base_url, datos, eventos):
    total, bytes_tot, ultimo, htmles = datos
    url = base_url + urllib.parse.quote(limpiar(nombre)) + "/"
    if total == 0:
        estado = '<span class="vacio">Sin archivos</span>'
    else:
        estado = '<span class="ok">Entregado</span>'
    fecha = fechas_html(eventos, ultimo)
    if bytes_tot >= 1024 * 1024:
        tam = "%.1f MB" % (bytes_tot / 1024 / 1024)
    elif bytes_tot >= 1024:
        tam = "%.0f KB" % (bytes_tot / 1024)
    else:
        tam = "%d B" % bytes_tot
    if htmles:
        enlaces = "<br>".join(
            '<a href="%s">%s</a>' % (
                urllib.parse.quote(limpiar(base_url + h)), esc(os.path.basename(h)))
            for h in htmles[:6]
        )
        if len(htmles) > 6:
            enlaces += "<br><span style='color:#777'>… y %d más</span>" % (len(htmles) - 6)
    else:
        enlaces = '<span style="color:#999">&mdash;</span>'
    return (
        "<tr>\n"
        '    <td><a href="%s"><b>%s</b></a></td>\n'
        "    <td>%s</td>\n"
        "    <td style='text-align:center'>%d</td>\n"
        "    <td style='text-align:center'>%s</td>\n"
        '    <td class="fechas">%s</td>\n'
        "    <td>%s</td>\n"
        "  </tr>" % (url, esc(nombre), estado, total, tam, fecha, enlaces)
    )


# ---------------------------------------------------------------------
# Menú y pie comunes (los mismos que en el resto de la web)
# ---------------------------------------------------------------------
SUB_POLOS = ["/polos-creativos/", "/poloscreativos/"]
SUB_COMERCIO = ["/comercio-electronico/tema1/", "/comercio-electronico/tema2/",
                "/comercio-electronico/tema3/", "/entregas.html"]


def nav(activo):
    """Menú de la web, común a todas las páginas.

    `activo` es el href de la página actual. Si queda dentro de un
    desplegable, el padre se marca como sección. Los desplegables llevan un
    botón con aria-expanded para abrirse con teclado o en pantalla táctil;
    el script /js/navegacion.js se encarga del comportamiento. En móvil el
    menú completo se pliega tras el botón «Menú»."""
    def item(href, texto, sangria=6):
        clases, attrs = [], []
        if href == activo:
            clases.append("activo")
            attrs.append('aria-current="page"')
        if clases:
            attrs.insert(0, 'class="%s"' % " ".join(clases))
        extra = (" " + " ".join(attrs)) if attrs else ""
        return '%s<li><a href="%s"%s>%s</a></li>' % (
            " " * sangria, href, extra, texto)

    def desplegable(id_sub, href, texto, etiqueta, seccion, hijos):
        attr = ' class="seccion"' if seccion else ""
        return """    <li class="desplegable">
      <a href="%s"%s>%s</a>
      <button class="submenu-toggle" type="button" aria-expanded="false" aria-controls="%s" aria-label="%s"><span aria-hidden="true">&#9662;</span></button>
      <ul class="submenu" id="%s">
%s
      </ul>
    </li>""" % (href, attr, texto, id_sub, etiqueta, id_sub,
                 "\n".join(hijos))

    polos = desplegable(
        "submenu-polos", "/polos-creativos/", "Polos creativos",
        "Mostrar u ocultar submen&uacute; de Polos creativos",
        activo in SUB_POLOS,
        [item("/polos-creativos/", "La actividad", 8),
         item("/poloscreativos/", "Trabajos de los alumnos", 8)])
    comercio = desplegable(
        "submenu-comercio", "/comercio-electronico/",
        "Comercio electr&oacute;nico",
        "Mostrar u ocultar submen&uacute; de Comercio electr&oacute;nico",
        activo in SUB_COMERCIO or activo == "/comercio-electronico/",
        [item("/comercio-electronico/tema1/",
              "Tema 1 &mdash; Bases de datos", 8),
         item("/comercio-electronico/tema2/", "Tema 2 &mdash; LaTeX", 8),
         item("/comercio-electronico/tema3/", "Tema 3 &mdash; HTML", 8),
         '        <li class="sep" aria-hidden="true"></li>',
         item("/entregas.html", "Entregas", 8)])

    return """<nav class="menu" aria-label="Men&uacute; principal">
  <button class="menu-toggle" type="button" aria-expanded="false" aria-controls="menu-principal">Men&uacute; <span aria-hidden="true">&#9662;</span></button>
  <ul id="menu-principal">
%s
%s
%s
%s
%s
%s
%s
%s
  </ul>
</nav>""" % (
        item("/", "Inicio", 4),
        polos,
        comercio,
        item("/aplicaciones-informaticas/", "Aplicaciones inform&aacute;ticas", 4),
        item("/calendario/", "Calendario", 4),
        item("/avisos/", "Avisos", 4),
        item("/listado/", "Listado", 4),
        item("/historial.html", "Historial", 4),
    )


def pie(etiqueta, cuando):
    """Pie de 4 columnas, idéntico al del resto de la web."""
    return """<footer class="pie-nuevo">
  <div class="pie-cols">
    <div>
      <h2>Servidor de clase</h2>
      <p>Raspberry Pi conectada al aula de inform&aacute;tica: publica el material del
      curso y recibe los trabajos que sub&eacute;is.</p>
      <p class="nota">Curso 2026&ndash;2027 &middot; disponible en la red del centro
      (puerto 80).</p>
    </div>
    <div>
      <h2>Materias</h2>
      <ul>
        <li><a href="/polos-creativos/">Polos creativos</a></li>
        <li><a href="/comercio-electronico/">Comercio electr&oacute;nico</a></li>
        <li><a href="/aplicaciones-informaticas/">Aplicaciones inform&aacute;ticas</a></li>
        <li><a href="/comercio-electronico/tema1/">Tema 1 &mdash; Bases de datos</a></li>
        <li><a href="/comercio-electronico/tema2/">Tema 2 &mdash; LaTeX</a></li>
        <li><a href="/comercio-electronico/tema3/">Tema 3 &mdash; HTML</a></li>
      </ul>
    </div>
    <div>
      <h2>Uso diario</h2>
      <ul>
        <li><a href="/entregas.html">Entregas de los alumnos</a></li>
        <li><a href="/historial.html">Historial de entregas</a></li>
        <li><a href="/avisos/">Avisos</a></li>
        <li><a href="/calendario/">Calendario de plazos</a></li>
        <li><a href="/listado/">Listado de archivos</a></li>
        <li><a href="/comercio-electronico/tema3/resumen/">Hoja de resumen</a></li>
        <li><a href="/#novedades">Novedades</a></li>
        <li><a href="/poloscreativos/">Trabajos publicados</a></li>
      </ul>
    </div>
    <div>
      <h2>C&oacute;mo conectarte</h2>
      <ul>
        <li>Navegador: <a href="/">raspberrypi.local</a></li>
        <li>FTP: puerto 21</li>
        <li>Panel de administraci&oacute;n: puerto 9090</li>
      </ul>
      <p class="nota">Las credenciales est&aacute;n en el <code>LEEME</code> de
      <a href="/polos-creativos/">Polos creativos</a>.</p>
    </div>
  </div>
  <div class="pie-final">
    Servidor Raspberry Pi del aula de inform&aacute;tica &middot; Curso 2026&ndash;2027<br>
    %s &middot; <b>generada el %s</b>
  </div>
</footer>""" % (etiqueta, cuando)


# El comportamiento del menú vive en /js/navegacion.js (común a todas las páginas).


def url_carpeta(clave):
    """URL de la carpeta de un alumno a partir de su clave de registro."""
    if "/" in clave:
        sub, nom = clave.split("/", 1)
        return "/%s/%s/" % (sub, urllib.parse.quote(limpiar(nom)))
    return "/%s/" % urllib.parse.quote(limpiar(clave))


TIPOS = {
    "inicial": ("Carga inicial", "inicial"),
    "nuevo": ("Subida", "subida"),
    "modificado": ("Modificado", "modificado"),
    "borrado": ("Borrado", "borrado"),
}
ORDEN_TIPOS = ("inicial", "nuevo", "modificado", "borrado")
MAX_FILAS = 1500          # tope de filas en el historial (el registro guarda 4000)

SCRIPT_FILTRO = """<script>
(function () {
  var fc = document.getElementById('f-carpeta');
  var ft = document.getElementById('f-tipo');
  var cuenta = document.getElementById('f-cuenta');
  var filas = document.querySelectorAll('#historial tr[data-carpeta]');
  function aplicar() {
    var c = fc.value, t = ft.value, n = 0;
    for (var i = 0; i < filas.length; i++) {
      var f = filas[i];
      var ok = (!c || f.getAttribute('data-carpeta') === c) &&
               (!t || f.getAttribute('data-tipo') === t);
      f.style.display = ok ? '' : 'none';
      if (ok) n++;
    }
    cuenta.textContent = n + ' de ' + filas.length + ' registros';
  }
  fc.addEventListener('change', aplicar);
  ft.addEventListener('change', aplicar);
  aplicar();
})();
</script>"""


def pagina_historial(eventos, cuando):
    """Escribe /srv/actividad4eso/historial.html: todas las entregas del
    registro, de la más reciente a la más antigua, con filtro por carpeta
    y por tipo de evento."""
    filas = sorted(eventos, key=lambda e: (e["t"], e["carpeta"]), reverse=True)
    total = len(filas)
    mostradas = filas[:MAX_FILAS]
    carpetas = sorted({e["carpeta"] for e in filas})

    # etiquetas del filtro (si un nombre se repite entre grupos, se nota)
    nombres = {}
    for c in carpetas:
        nombres.setdefault(c.split("/")[-1], []).append(c)
    opciones_carpeta = []
    for c in carpetas:
        nom = c.split("/")[-1]
        grupo = c.split("/")[0] if "/" in c else "ra&iacute;z"
        etiqueta = "%s (%s)" % (nom, grupo) if len(nombres[nom]) > 1 else nom
        opciones_carpeta.append('<option value="%s">%s</option>'
                                % (esc(c), esc(etiqueta)))

    presentes = {e["tipo"] for e in filas}
    opciones_tipo = ['<option value="%s">%s</option>' % (k, TIPOS[k][0])
                     for k in ORDEN_TIPOS if k in presentes]
    ultima = fecha_corta(filas[0]["t"]) if filas else "&mdash;"

    trs = []
    for e in mostradas:
        texto, clase = TIPOS.get(e["tipo"], (e["tipo"], "inicial"))
        trs.append(
            '    <tr data-carpeta="%s" data-tipo="%s">\n'
            '      <td>%s</td>\n'
            '      <td><a href="%s"><b>%s</b></a></td>\n'
            '      <td><code>%s</code></td>\n'
            '      <td style="text-align:center"><span class="tipo %s">%s</span></td>\n'
            '    </tr>'
            % (esc(e["carpeta"]), esc(e["tipo"]), fecha_corta(e["t"]),
               url_carpeta(e["carpeta"]), esc(e["carpeta"].split("/")[-1]),
               esc(e["archivo"]), clase, texto))

    if trs:
        tabla = """  <table id="historial">
    <caption class="sr-only">Historial de entregas</caption>
    <tr>
      <th scope="col" style="width:16%%">Fecha</th>
      <th scope="col" style="width:24%%">Carpeta</th>
      <th scope="col" style="width:38%%">Archivo</th>
      <th scope="col" style="width:22%%">Tipo</th>
    </tr>
%s
  </table>""" % "\n".join(trs)
        filtro = """<div class="filtro">
  <label for="f-carpeta">Carpeta:<select id="f-carpeta"><option value="">Todas</option>%s</select></label>
  <label for="f-tipo">Tipo:<select id="f-tipo"><option value="">Todos</option>%s</select></label>
  <span class="cuenta" id="f-cuenta" aria-live="polite">%d registros</span>
  <a class="ir" href="/entregas.html">Tabla de entregas &rarr;</a>
</div>""" % ("\n".join(opciones_carpeta), "\n".join(opciones_tipo),
             len(mostradas))
    else:
        tabla = "  <div class='aviso'>Todav&iacute;a no hay entregas registradas.</div>"
        filtro = ""

    nota = ""
    if total > len(mostradas):
        nota = ("<p class='migas'>Se muestran los <b>%d</b> registros m&aacute;s "
                "recientes de los <b>%d</b> que hay en el registro.</p>"
                % (len(mostradas), total))

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Historial de entregas &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

%s

<header class="cabecera">
  <h1>Historial de entregas</h1>
  <p>Todas las entregas, archivo a archivo &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; <a href="/entregas.html">Entregas</a> &rsaquo; Historial</p>

<div class="aviso">
  <b>P&aacute;gina autom&aacute;tica.</b> Se genera sola con el registro de entregas y
  <b>no se edita a mano</b>: cualquier cambio que hagas aqu&iacute; se perder&aacute;.
  &Uacute;ltima generaci&oacute;n: <b>%s</b>.
</div>

<div class="resumen">
  <div><b>%d</b><span>registros</span></div>
  <div><b>%d</b><span>carpetas</span></div>
  <div class="fecha"><b>%s</b><span>&uacute;ltima subida</span></div>
</div>

%s
%s
%s

<div class="consejo">
  <b>C&oacute;mo se lee:</b> cada l&iacute;nea es un archivo que ha llegado (o que se ha
  borrado) de la carpeta de un alumno, con la hora exacta en que se subi&oacute; al servidor.
  <span class="tipo subida">Subida</span> es un archivo nuevo;
  <span class="tipo modificado">Modificado</span> es una reentrega (han vuelto a subir el
  mismo archivo); <span class="tipo inicial">Carga inicial</span> es lo que ya estaba
  subido cuando se puso en marcha el registro; <span class="tipo borrado">Borrado</span>
  es un archivo eliminado. Los dos desplegables de arriba dejan ver s&oacute;lo un alumno
  o s&oacute;lo un tipo de evento. En la <a href="/entregas.html">tabla de entregas</a>
  estas mismas l&iacute;neas aparecen agrupadas: lo que se sube con menos de 30 minutos de
  diferencia entre un archivo y otro cuenta como una entrega.
</div>

</main>

%s

%s

</body>
</html>
""" % (nav("/historial.html"), cuando, total, len(carpetas),
       ultima, filtro, nota, tabla,
       pie("Historial de entregas", cuando), SCRIPT_FILTRO)

    return escribir_si_cambia(SALIDA_HIST, pagina)


def main():
    ahora = datetime.datetime.now()
    cuando = ahora.strftime("%d/%m/%Y %H:%M:%S")
    secciones = []
    total_carpetas = con_archivos = sin_archivos = 0
    eventos = actualizar_historial()      # registra subidas y da el historial
    avisos = agrupar_avisos(leer_avisos())  # avisos publicados (fuente: avisos.txt)
    escritos = []                          # lo que se toca en esta ejecución

    for titulo, subcarpeta in GRUPOS:
        base = os.path.join(RAIZ, subcarpeta)
        url_base = "/" + subcarpeta + "/"
        if not os.path.isdir(base):
            continue
        carpetas = sorted(
            d for d in os.listdir(base)
            if os.path.isdir(os.path.join(base, d)) and not d.startswith(".")
        )
        if not carpetas:
            continue
        filas = []
        for c in carpetas:
            datos = analizar_carpeta(os.path.join(base, c))
            filas.append(carpeta_html(c, url_base, datos,
                                      eventos.get("%s/%s" % (subcarpeta, c), [])))
            total_carpetas += 1
            if datos[0]:
                con_archivos += 1
            else:
                sin_archivos += 1
        secciones.append((titulo, "\n  ".join(filas)))

    # Carpetas 4ESO_* en la raíz (la actividad del LEEME)
    raiz_4eso = sorted(
        d for d in os.listdir(RAIZ)
        if d.startswith(PREFIJO_RAIZ) and os.path.isdir(os.path.join(RAIZ, d))
    )
    if raiz_4eso:
        filas = []
        for c in raiz_4eso:
            datos = analizar_carpeta(os.path.join(RAIZ, c))
            filas.append(carpeta_html(c, "/", datos, eventos.get(c, [])))
            total_carpetas += 1
            if datos[0]:
                con_archivos += 1
            else:
                sin_archivos += 1
        secciones.append(("Actividad &laquo;Trabajando con un servidor&raquo; (4ESO)",
                          "\n  ".join(filas)))

    tablas = []
    for titulo, filas in secciones:
        tablas.append("""  <h2>%s</h2>
  <table>
    <caption class="sr-only">%s</caption>
    <tr>
      <th scope="col" style="width:21%%">Carpeta</th>
      <th scope="col" style="width:11%%">Estado</th>
      <th scope="col" style="width:7%%">Archivos</th>
      <th scope="col" style="width:8%%">Tama&ntilde;o</th>
      <th scope="col" style="width:24%%">Entregas</th>
      <th scope="col" style="width:29%%">P&aacute;ginas .html</th>
    </tr>
    %s
  </table>""" % (titulo, titulo, filas))

    if not tablas:
        tablas.append("  <div class='aviso'>Todav&iacute;a no hay carpetas de alumnos creadas.</div>")

    pagina = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Entregas de los alumnos &mdash; Servidor de clase</title>
<link rel="stylesheet" href="/css/estilos.css">
<script src="/js/navegacion.js" defer></script>
</head>
<body>
<a class="saltar" href="#contenido">Saltar al contenido</a>

%s

<header class="cabecera">
  <h1>Entregas de los alumnos</h1>
  <p>Estado de las carpetas &mdash; Curso 2026&ndash;2027</p>
</header>

<main id="contenido" tabindex="-1">

<p class="migas"><a href="/">Inicio</a> &rsaquo; Entregas</p>

<div class="aviso">
  <b>P&aacute;gina autom&aacute;tica.</b> Se genera sola cada vez que se ejecuta el script de
  entregas y <b>no se edita a mano</b>: cualquier cambio que hagas aqu&iacute; se perder&aacute;.
  &Uacute;ltima generaci&oacute;n: <b>%s</b>.
</div>

<div class="resumen">
  <div><b>%d</b><span>carpetas</span></div>
  <div><b>%d</b><span>con archivos</span></div>
  <div><b>%d</b><span>sin archivos</span></div>
</div>

%s

 <div class="consejo">
  <b>C&oacute;mo se lee:</b> <span class="ok">Entregado</span> significa que hay al menos un
  archivo en la carpeta; <span class="vacio">Sin archivos</span> todav&iacute;a no ha subido
  nada. La columna <i>Entregas</i> guarda <b>todas</b> las entregas de esa carpeta, de la
  m&aacute;s reciente a la m&aacute;s antigua: la de arriba, en negrita, es la &uacute;ltima
  entrega (la que se comprueba) y debajo quedan las anteriores. Las subidas hechas con menos
  de 30 minutos de diferencia entre un archivo y otro cuentan como <b>una sola entrega</b>
  y salen con su franja horaria (p. ej. <i>10:33&ndash;10:56</i>); si pasas el rat&oacute;n
  por encima ves los archivos de esa entrega. Si se borra alg&iacute;n archivo, sale en rojo
  debajo. Las p&aacute;ginas <code>.html</code> se abren con un clic. Para verlo todo archivo
  a archivo, con filtro por alumno, est&aacute; el <a href="/historial.html">historial completo</a>.
</div>

</main>

%s

</body>
</html>
""" % (
        nav("/entregas.html"),
        ahora.strftime("%d/%m/%Y %H:%M:%S"),
        total_carpetas, con_archivos, sin_archivos,
        "\n\n".join(tablas),
        pie("Entregas de los alumnos", ahora.strftime("%d/%m/%Y %H:%M:%S")),
    )

    if escribir_si_cambia(SALIDA, pagina):
        escritos.append("entregas.html")

    # historial completo (todas las entregas, archivo a archivo)
    if pagina_historial([e for lista in eventos.values() for e in lista], cuando):
        escritos.append("historial.html")

    # avisos: página pública, banner de la portada y formulario de gestión
    if pagina_avisos(avisos, cuando):
        escritos.append("avisos/index.html")
    if actualizar_portada(avisos):
        escritos.append("index.html (aviso)")
    if pagina_gestion(avisos, cuando):
        escritos.append("gestion/index.html")
    escritos.extend(pagina_notas(cuando))   # índice y páginas de las clases
    if pagina_calendario(cuando):
        escritos.append("calendario/index.html")
    if pagina_listado(cuando):
        escritos.append("listado/index.html")

    # la cola de correo se manda sola, una vez por minuto
    if procesar_cola():
        escritos.append("correo")

    if escritos:
        print("[%s] actualizado: %s" % (cuando, ", ".join(escritos)))
    return escritos


if __name__ == "__main__":
    main()
