#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lee la estacion meteorologica de La Silla y deja un JSON para la pagina.

La pagina es estatica y vive en github.io, asi que no puede leer a ESO por su cuenta:
el servidor de ESO no manda la cabecera CORS que el navegador exige. Y ademas se cae a
ratos (el 17 de diciembre de 2026 estuvo horas sin responder). Por eso lo lee esto, en
el servidor, cada diez minutos.

Dos fuentes, en este orden:

  1. www.ls.eso.org/lasilla/dimm/meteo_light.html -- el monitor del cerro. Trae todo:
     temperatura, humedad, rocio, presion, pirgeometro, altura del Sol y seeing.
  2. archive.eso.org -- el archivo cientifico de ESO, en otro servidor. Trae lo basico
     (temperatura, humedad, rocio, presion) y el seeing del DIMM. No trae el pirgeometro
     ni la altura del Sol, asi que esas tarjetas no salen cuando se usa este camino.

Si las dos fallan, se conserva lo ultimo publicado: vale mas un dato de hace media hora,
con su hora a la vista, que una fila vacia.

Uso: estacion.py <salida.json> [<previo.json>]
"""
import json, re, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

MONITOR = 'https://www.ls.eso.org/lasilla/dimm/meteo_light.html'
ARCHIVO = 'https://archive.eso.org/wdb/wdb/asm/%s/query'
ESPERA  = 25


def baja(url, espera=ESPERA):
    p = urllib.request.Request(url, headers={'User-Agent': 'lasilla-3d/1.0'})
    with urllib.request.urlopen(p, timeout=espera) as r:
        return r.read().decode('utf-8', 'replace')


# --- fuente 1: el monitor del cerro ---------------------------------------

def plano(s):
    s = re.sub(r'<[^>]*>', ' ', s)
    s = re.sub(r'&#0?32;|&nbsp;', ' ', s)
    s = re.sub(r'&#x[0-9a-fA-F]+;|&[a-z]+;', ' ', s)
    return re.sub(r'\s+', ' ', s)


def valor(txt, etiqueta):
    m = re.search(etiqueta + r'\s*:?\s*\|?\s*(-?\d+(?:\.\d+)?)', txt, re.I)
    return float(m.group(1)) if m else None


def del_monitor():
    txt = plano(baja(MONITOR))
    if not re.search(r'Humidity', txt, re.I):
        raise ValueError('la pagina no trae la tabla')
    ut = re.search(r'UT\s*:?\s*\|?\s*(\d{4}-\d\d-\d\d)\s*\|?\s*(\d\d:\d\d)', txt)
    d = {'fuente': 'monitor',
         'ut':     (ut.group(1) + ' ' + ut.group(2)) if ut else None,
         'temp':   valor(txt, 'Temperature'),
         'hum':    valor(txt, 'Humidity'),
         'rocio':  valor(txt, 'Dew Point'),
         'pres':   valor(txt, r'Atm\. Pressure'),
         'nub':    valor(txt, 'Clouds'),
         'sol':    valor(txt, 'Sun Altitude'),
         'seeing': valor(txt, 'DIMM Seeing')}
    if d['hum'] is None or d['temp'] is None:
        raise ValueError('faltan los valores basicos')
    return d


# --- fuente 2: el archivo cientifico --------------------------------------

def filas(tabla, horas, columnas):
    ahora = datetime.now(timezone.utc)
    desde = (ahora - timedelta(hours=horas)).strftime('%Y-%m-%dT%H:%M:%S')
    hasta = (ahora + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%S')
    url = (ARCHIVO % tabla) + '?wdbo=csv/download&max_rows_returned=2000' + \
          '&start_date=' + desde + '..' + hasta + columnas
    out = []
    for ln in baja(url).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith('#') or ln.startswith('Date time'):
            continue
        out.append(ln.split(','))
    return out


def num(c):
    c = c.strip()
    try:
        return float(c)
    except ValueError:
        return None


def del_archivo():
    # columnas: fecha, presion, presion normalizada, temp 30m, temp 2m, temp suelo,
    #           rocio 2m, humedad 2m, ... (el resto es viento, que no se usa)
    met = filas('meteo_lasilla', 3, '&tab_press=on&tab_rhum=on&tab_temp1=on&tab_tempdew1=on')
    if not met:
        raise ValueError('el archivo no trae filas recientes')
    f = met[-1]
    d = {'fuente': 'archivo',
         'ut':     f[0].replace('T', ' ')[:16],
         'pres':   num(f[1]),
         'temp':   num(f[4]),
         'rocio':  num(f[6]),
         'hum':    num(f[7]),
         'nub':    None, 'sol': None, 'seeing': None}
    if d['temp'] is None or d['hum'] is None:
        raise ValueError('faltan los valores basicos')
    # El DIMM solo mide de noche. Solo se publica si es de hace poco: un seeing de
    # hace seis horas no dice nada de como esta el cerro ahora.
    try:
        see = filas('ambient_lasilla', 2, '')
        if see:
            t = datetime.strptime(see[-1][0], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - t) < timedelta(minutes=25):
                d['seeing'] = num(see[-1][1])
    except Exception:
        pass
    return d


# --- salida ----------------------------------------------------------------

def main():
    salida = sys.argv[1]
    previo = sys.argv[2] if len(sys.argv) > 2 else None
    d = None
    for leer in (del_monitor, del_archivo):
        try:
            d = leer()
            break
        except Exception as e:
            print('%s fallo: %s' % (leer.__name__, e), file=sys.stderr)
    if d is None:
        if previo:
            try:
                with open(previo, encoding='utf-8') as f:
                    viejo = json.load(f)
                print('las dos fuentes fallaron: se conserva lo anterior', file=sys.stderr)
                with open(salida, 'w', encoding='utf-8') as f:
                    json.dump(viejo, f, ensure_ascii=False)
                return 0
            except Exception:
                pass
        print('las dos fuentes fallaron y no hay nada anterior', file=sys.stderr)
        return 1
    d['leido'] = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')
    with open(salida, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False)
    print(json.dumps(d, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
