#!/usr/bin/env python3
"""
Descarga semanal de centros de belleza, estética y médico-estéticos
(España + Andorra) desde OpenStreetMap y los guarda en data/*.json.

Mejoras automáticas incluidas en cada ejecución:
  - Clasificación por tipo (estética/belleza, médico-estético, peluquería)
  - Municipio asignado por el límite administrativo real
  - Teléfonos, webs y emails normalizados
  - Duplicados eliminados
  - Puntuación de calidad de la ficha (0-100)
  - Detección de negocios nuevos y desaparecidos (data/cambios.json)
  - Protección: si una descarga sale incompleta, se conservan los datos anteriores
"""
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

DATA = Path("data")
HOY = date.today().isoformat()

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
]

PROVINCIAS = [
    ("ES-C", "A Coruña"), ("ES-VI", "Álava"), ("ES-AB", "Albacete"), ("ES-A", "Alicante"),
    ("ES-AL", "Almería"), ("ES-O", "Asturias"), ("ES-AV", "Ávila"), ("ES-BA", "Badajoz"),
    ("ES-PM", "Illes Balears"), ("ES-B", "Barcelona"), ("ES-BU", "Burgos"), ("ES-CC", "Cáceres"),
    ("ES-CA", "Cádiz"), ("ES-S", "Cantabria"), ("ES-CS", "Castellón"), ("ES-CR", "Ciudad Real"),
    ("ES-CO", "Córdoba"), ("ES-CU", "Cuenca"), ("ES-GI", "Girona"), ("ES-GR", "Granada"),
    ("ES-GU", "Guadalajara"), ("ES-SS", "Gipuzkoa"), ("ES-H", "Huelva"), ("ES-HU", "Huesca"),
    ("ES-J", "Jaén"), ("ES-LO", "La Rioja"), ("ES-GC", "Las Palmas"), ("ES-LE", "León"),
    ("ES-L", "Lleida"), ("ES-LU", "Lugo"), ("ES-M", "Madrid"), ("ES-MA", "Málaga"),
    ("ES-MU", "Murcia"), ("ES-NA", "Navarra"), ("ES-OR", "Ourense"), ("ES-P", "Palencia"),
    ("ES-PO", "Pontevedra"), ("ES-SA", "Salamanca"), ("ES-TF", "Santa Cruz de Tenerife"),
    ("ES-SG", "Segovia"), ("ES-SE", "Sevilla"), ("ES-SO", "Soria"), ("ES-T", "Tarragona"),
    ("ES-TE", "Teruel"), ("ES-TO", "Toledo"), ("ES-V", "Valencia"), ("ES-VA", "Valladolid"),
    ("ES-BI", "Bizkaia"), ("ES-ZA", "Zamora"), ("ES-Z", "Zaragoza"), ("ES-CE", "Ceuta"),
    ("ES-ML", "Melilla"),
]
ANDORRA = ("AD", "Andorra")

# Palabras que delatan un centro estético / médico-estético por el nombre
NOMBRE_RE = r"est[eé]tic|medicina est|dermat|l[aá]ser|cirug[ií]a pl[aá]stica|depilaci|micropigment|belleza|beauty"


def area_prov(codigo, con_nivel=True):
    if codigo == "AD":
        return '["ISO3166-1"="AD"]'
    nivel = '["admin_level"="6"]' if con_nivel else ""
    return f'["ISO3166-2"="{codigo}"]{nivel}'


def construir_queries(codigo, con_nivel=True):
    """Varias consultas pequeñas (los servidores públicos rechazan las grandes)."""
    nivel_muni = "7" if codigo == "AD" else "8"
    cab = f'[out:json][timeout:180];\narea{area_prov(codigo, con_nivel)}->.prov;\n'
    q_belleza = cab + '(nwr["shop"~"^(beauty|hairdresser)$"](area.prov););\nout center tags;\n'
    q_clinicas = cab + f"""(
  nwr["healthcare"]["name"~"{NOMBRE_RE}",i](area.prov);
  nwr["amenity"~"^(clinic|doctors)$"]["name"~"{NOMBRE_RE}",i](area.prov);
  nwr["office"]["name"~"est[eé]tic",i](area.prov);
  nwr["name"~"est[eé]tic",i]["shop"](area.prov);
);
out center tags;
"""
    q_munis = cab + f'rel["boundary"="administrative"]["admin_level"="{nivel_muni}"](area.prov);\nout center tags;\n'
    return [("belleza", q_belleza, True), ("clínicas", q_clinicas, True), ("municipios", q_munis, False)]


def descargar_todo(codigo, con_nivel=True):
    elementos = []
    for etiqueta, q, obligatoria in construir_queries(codigo, con_nivel):
        try:
            j = descargar(q)
            elementos += j.get("elements", [])
            print(f"   {etiqueta}: {len(j.get('elements', []))}", flush=True)
        except Exception as e:  # noqa: BLE001
            if obligatoria:
                raise
            print(f"   ⚠ {etiqueta} no disponible ({e}); se usará la dirección de cada centro", flush=True)
        time.sleep(4)
    return {"elements": elementos}


def descargar(query):
    """POST a Overpass con reintentos, espera creciente y diagnóstico claro."""
    ultimo = "sin intentos"
    for espera in (0, 20, 60, 120):
        if espera:
            print(f"   reintentando en {espera} s…", flush=True)
            time.sleep(espera)
        for ep in ENDPOINTS:
            host = ep.split("/")[2]
            try:
                r = requests.post(ep, data={"data": query}, timeout=(20, 280),
                                  headers={"User-Agent": "centros-espana-actualizador/1.1 (github.com/chusope88/centros-spain)",
                                           "Accept": "application/json"})
                if r.status_code != 200:
                    ultimo = f"HTTP {r.status_code} {re.sub(chr(10), ' ', r.text[:120])}"
                else:
                    try:
                        j = r.json()
                    except ValueError:
                        limpio = re.sub(r"<[^>]+>", " ", r.text)
                        limpio = re.sub(r"\\s+", " ", limpio).strip()
                        ultimo = f"respuesta no JSON: {limpio[:200]}"
                    else:
                        rem = j.get("remark", "")
                        if rem and ("error" in rem.lower() or not j.get("elements")):
                            ultimo = f"remark: {rem[:140]}"
                        else:
                            return j
            except Exception as e:  # noqa: BLE001
                ultimo = str(e)[:140]
            print(f"   {host}: {ultimo}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"Overpass no respondió: {ultimo}")


# ----------------------------------------------------------------------------
# Normalización
# ----------------------------------------------------------------------------
def norm_txt(s):
    s = (s or "").lower()
    for a, b in zip("áàäâéèëêíìïîóòöôúùüûñ", "aaaaeeeeiiiioooouuuun"):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def norm_tel(valor, pais):
    if not valor:
        return ""
    primero = re.split(r"[;,/]", valor)[0].strip()
    digitos = re.sub(r"[^\d+]", "", primero)
    if digitos.startswith("00"):
        digitos = "+" + digitos[2:]
    if not digitos.startswith("+"):
        digitos = ("+376" if pais == "AD" else "+34") + digitos
    if digitos.startswith("+34") and len(digitos) == 12:
        return f"+34 {digitos[3:6]} {digitos[6:9]} {digitos[9:]}"
    return digitos


def norm_web(valor):
    if not valor:
        return ""
    v = valor.split(";")[0].strip()
    if not v:
        return ""
    if not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    return v


def norm_email(valor):
    if not valor:
        return ""
    v = valor.split(";")[0].strip().lower()
    return v if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v) else ""


def clasificar(tags):
    nombre = (tags.get("name") or "")
    es_estetica_nombre = re.search(r"est[eé]tic|belleza|beauty|depilaci|micropigment", nombre, re.I)
    es_medico_nombre = re.search(
        r"m[eé]dic\w*\s+est[eé]tic|medicina\s+est[eé]tic|cirug[ií]a\s+pl[aá]stica|dermat|l[aá]ser|est[eé]tica\s+avanzada",
        nombre, re.I)
    clinica = tags.get("healthcare") or tags.get("amenity") in ("clinic", "doctors")
    if clinica and (es_medico_nombre or es_estetica_nombre):
        return "medico_estetico"
    if es_medico_nombre:
        return "medico_estetico"
    if tags.get("shop") == "beauty" or es_estetica_nombre:
        return "estetica"
    if tags.get("shop") == "hairdresser":
        return "peluqueria"
    return "estetica"


def calidad(r):
    puntos = 0
    puntos += 25 if r["telefono"] else 0
    puntos += 15 if r["web"] else 0
    puntos += 10 if r["email"] else 0
    puntos += 20 if r["direccion"] else 0
    puntos += 10 if r["horario"] else 0
    puntos += 5 if (r["instagram"] or r["facebook"]) else 0
    puntos += 15 if r["municipio"] else 0
    return puntos


def construir_registro(el, muni, provincia, pais, previo):
    tags = el.get("tags", {})
    nombre = tags.get("name") or tags.get("brand") or tags.get("operator")
    if not nombre:
        return None
    if el["type"] == "node":
        lat, lon = el.get("lat"), el.get("lon")
    else:
        c = el.get("center") or {}
        lat, lon = c.get("lat"), c.get("lon")
    if lat is None or lon is None:
        return None

    calle = " ".join(x for x in [tags.get("addr:street"), tags.get("addr:housenumber")] if x)
    cp = tags.get("addr:postcode", "")
    direccion = ", ".join(x for x in [calle, cp] if x)
    municipio = muni or tags.get("addr:city") or ""

    rid = f"{el['type'][0]}{el['id']}"
    tel = tags.get("phone") or tags.get("contact:phone") or tags.get("mobile") or tags.get("contact:mobile")
    ig = tags.get("contact:instagram") or tags.get("instagram") or ""
    fb = tags.get("contact:facebook") or tags.get("facebook") or ""
    r = {
        "id": rid,
        "nombre": nombre.strip(),
        "tipo": clasificar(tags),
        "direccion": direccion,
        "municipio": municipio,
        "provincia": provincia,
        "pais": pais,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "telefono": norm_tel(tel, pais),
        "email": norm_email(tags.get("email") or tags.get("contact:email")),
        "web": norm_web(tags.get("website") or tags.get("contact:website") or tags.get("url")),
        "instagram": ig,
        "facebook": fb,
        "horario": tags.get("opening_hours", ""),
        "first_seen": previo.get(rid, {}).get("first_seen", HOY),
    }
    r["calidad"] = calidad(r)
    return r


def _dist2(lat1, lon1, lat2, lon2):
    # distancia aproximada al cuadrado en km² (suficiente para comparar)
    from math import cos, radians
    dx = (lon1 - lon2) * 111.32 * cos(radians((lat1 + lat2) / 2))
    dy = (lat1 - lat2) * 110.57
    return dx * dx + dy * dy


def procesar(data, provincia, pais, nivel_muni, previo):
    munis, cands = {}, []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if (el.get("type") == "relation" and tags.get("boundary") == "administrative"
                and tags.get("admin_level") == nivel_muni):
            c = el.get("center") or {}
            if tags.get("name") and c.get("lat") is not None:
                munis[tags["name"]] = (c["lat"], c["lon"])
        else:
            cands.append(el)
    centros = list(munis.items())

    vistos = {}
    for el in cands:
        reg = construir_registro(el, None, provincia, pais, previo)
        if not reg:
            continue
        if not reg["municipio"] and centros:
            nombre_m, (la, lo) = min(centros, key=lambda m: _dist2(reg["lat"], reg["lon"], m[1][0], m[1][1]))
            if _dist2(reg["lat"], reg["lon"], la, lo) <= 25 * 25:
                reg["municipio"] = nombre_m
        vistos[(el.get("type"), el.get("id"))] = reg

    # Deduplicar: mismo nombre y misma zona (~50 m): nos quedamos con la ficha más completa
    mejores = {}
    for r in vistos.values():
        k = (norm_txt(r["nombre"]), round(r["lat"] * 2000), round(r["lon"] * 2000))
        if k not in mejores or r["calidad"] > mejores[k]["calidad"]:
            mejores[k] = r
    return sorted(mejores.values(), key=lambda r: (r["municipio"], r["nombre"]))


def cargar_previo():
    previo, por_prov = {}, {}
    for f in DATA.glob("*.json"):
        if f.name in ("index.json", "cambios.json"):
            continue
        try:
            regs = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        por_prov[f.stem] = regs
        for r in regs:
            previo[r["id"]] = r
    return previo, por_prov


def main():
    DATA.mkdir(exist_ok=True)
    previo, previo_por_prov = cargar_previo()
    hubo_previo = bool(previo)

    index_prev = {}
    if (DATA / "index.json").exists():
        try:
            index_prev = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            index_prev = {}

    lista = [(c, n, "ES") for c, n in PROVINCIAS] + [(ANDORRA[0], ANDORRA[1], "AD")]
    resumen, nuevos, eliminados, fallidas = [], [], [], []

    pendientes = lista
    for pasada in (1, 2):
      if pasada == 2:
        if not fallidas:
            break
        print(f"\n=== Segunda pasada: {len(fallidas)} provincias pendientes (espera 10 min) ===", flush=True)
        time.sleep(600)
        pendientes = [x for x in lista if x[1] in fallidas]
        fallidas.clear()
        resumen_prev = {p['codigo']: p for p in resumen}
        resumen = [p for p in resumen if p['codigo'] not in {x[0] for x in pendientes}]
      for codigo, nombre, pais in pendientes:
          print(f"== {nombre} ({codigo})", flush=True)
          nivel_muni = "7" if pais == "AD" else "8"
          registros = None
          for con_nivel in (True, False):
              try:
                  data = descargar_todo(codigo, con_nivel)
                  registros = procesar(data, nombre, pais, nivel_muni, previo)
                  if registros or pais == "AD":
                      break
              except Exception as e:  # noqa: BLE001
                  print(f"   error: {e}", flush=True)
                  registros = None
                  break
              time.sleep(3)

          antiguos = previo_por_prov.get(codigo, [])
          if registros is None or (len(antiguos) >= 20 and len(registros) < 0.5 * len(antiguos)):
              print(f"   ⚠ descarga incompleta, se conservan los datos anteriores ({len(antiguos)})", flush=True)
              fallidas.append(nombre)
              registros = antiguos
          else:
              ids_nuevos = {r["id"] for r in registros}
              ids_viejos = {r["id"] for r in antiguos}
              if hubo_previo:
                  nuevos += [{"id": r["id"], "nombre": r["nombre"], "municipio": r["municipio"], "provincia": nombre}
                             for r in registros if r["id"] not in ids_viejos]
                  eliminados += [{"id": r["id"], "nombre": r["nombre"], "municipio": r["municipio"], "provincia": nombre}
                                 for r in antiguos if r["id"] not in ids_nuevos]

          (DATA / f"{codigo}.json").write_text(
              json.dumps(registros, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
          resumen.append({"codigo": codigo, "nombre": nombre, "pais": pais, "total": len(registros)})
          print(f"   {len(registros)} centros", flush=True)
          time.sleep(10)  # cortesía con el servidor público

    total = sum(p["total"] for p in resumen)
    index = {
        "actualizado": HOY,
        "primera_carga": index_prev.get("primera_carga", HOY),
        "total": total,
        "provincias": resumen,
        "provincias_con_fallo": fallidas,
    }
    (DATA / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")

    historial = []
    if (DATA / "cambios.json").exists():
        try:
            historial = json.loads((DATA / "cambios.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            historial = []
    historial.insert(0, {
        "fecha": HOY, "total": total,
        "nuevos": len(nuevos), "eliminados": len(eliminados),
        "detalle_nuevos": nuevos[:300], "detalle_eliminados": eliminados[:300],
        "provincias_con_fallo": fallidas,
    })
    (DATA / "cambios.json").write_text(
        json.dumps(historial[:8], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    print(f"\nListo: {total} centros. Nuevos: {len(nuevos)}. Desaparecidos: {len(eliminados)}. "
          f"Provincias con fallo: {fallidas or 'ninguna'}")
    if len(fallidas) > 20:
        sys.exit("Demasiados fallos: Overpass probablemente no estaba disponible.")


if __name__ == "__main__":
    main()
