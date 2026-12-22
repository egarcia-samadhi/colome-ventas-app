"""Acceso a la API ORDS de Colome (ig_ventas) para el Cruce AFIP.

Metodologia validada 2026-10-07 (ver ARQUITECTURA.md "Cruce AFIP -- ya NO
placeholder" para el detalle completo de la investigacion que llevo a esto):
- Paginar por RANGO DE MES COMPLETO pierde y duplica filas (bug real del
  endpoint, no confirmado el motivo exacto). Bajar SIEMPRE dia por dia.
- FECHA_DESDE=FECHA_HASTA=mismo dia tambien devuelve filas de dias vecinos
  (limite de fecha no es un corte limpio) -- dedupe SIEMPRE por (id, det_id)
  de forma GLOBAL (entre todos los dias del rango), nunca por dia aislado.
- El monto neto de una linea (comparable contra Imp.Neto Gravado+No
  Gravado+Exentas de AFIP) es directamente `valor_mon_loc` (ARS) o
  `valor_venta_mon_ext` (USD, lineas con t_moneda='X') -- NUNCA
  precio_neto*cantidad (rompe en lineas de servicio/ajuste con cantidad=0,
  ej. "GASTOS A RECUPERAR", "TRADE DEALS").
- El join entre ig_ventas y afip_comprobantes es por CAE (r_cae en
  ig_ventas = cod_autorizacion en AFIP) -- pero ALGUNAS lineas (ej. Facturas
  E/exportacion) traen r_cae=None en la API aunque el comprobante exista: no
  asumir "falta" solo por CAE vacio.

Cache en disco (persistente, mismo volumen /data que la DB) por dia
descargado -- evita re-pegarle a la API externa en cada carga de la pestaña.
"""
import json
import os
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

BASE = "http://51.161.76.107:8080/ords/redv12_emp001/redline_bi/ig_ventas"
from redline_sync import marcar_sync_ok

CACHE_DIR = Path(os.environ.get("IG_VENTAS_CACHE_DIR", "/data/ig_ventas_cache"))
TIPOS_VALIDOS = {"FACTURAS VENTAS", "NOTA CREDITO VENTA", "NOTAS DE DEBITO VENTAS"}
# ig_ventas trae líneas de 3 grupos (`d_grupo`): INSUMOS, SERVICIOS, VINOS **
# -- "SERVICIOS" incluye hospitalidad/Estancia Colomé (habitaciones, menúes,
# visitas, degustaciones, vestimenta, cafetería), que NO es "Ventas" para la
# empresa. Confirmado 2026-10-08 contra el archivo real que usa Colomé
# (`Operaciones_de_Ventas.xlsx` -> hoja "Base de Ventas Colome"): el 100% de
# esas filas tiene `D Grupo = "VINOS **"`, sin una sola excepción -- ese es
# el universo real de "Panel de Ventas" para la empresa, no una decisión de
# Claude. Un `D TipoCliente`/`D Canal Venta` = "Hospitalidad"/"Estancia
# Colomé" SÍ puede aparecer ahí -- es vino vendido a través del canal de la
# estancia/vinoteca del hotel, no ingreso de hotelería.
GRUPO_VALIDO = "VINOS **"

# ig_ventas trae ~180 columnas por línea, pero los consumidores de este
# módulo solo usan un subconjunto. Cacheadas completas, 92 días de
# jul-ago-sep 2026 pesaban 246 MB en disco y cada request de Cruce AFIP
# tardaba ~2.5s SOLO en leer+parsear ese JSON de nuevo (encontrado
# 2026-10-08, Ezequiel: "cruce afip, veo que tarda un montón en mostrar los
# datos") -- recortar a estos campos en el momento de cachear reduce el
# peso ~90% sin cambiar ningún resultado (nunca se lee ningún otro campo de
# una fila cacheada). Si se agrega un consumidor nuevo que necesite otro
# campo, agregarlo acá ANTES de usarlo -- y regenerar (no solo reformatear)
# el cache ya escrito con los campos viejos, porque un campo que faltaba al
# cachear no se puede recuperar sin volver a pedirlo a la API externa.
CAMPOS_USADOS = (
    "id", "det_id", "d_tipo_compro", "r_cae", "t_moneda",
    "valor_venta_mon_ext", "valor_venta_mon_alt", "valor_mon_loc",
    "d_comprobante", "numero", "fecha", "periodo", "n_provincia",
    "d_oficina", "d_categoria", "d_canal_venta", "d_zona_comercial",
    "d_pais", "d_rubro", "d_marca", "n_cliente", "cantidad_cajas9l",
    # agregado 2026-12-21 para Maestro de Clientes (c_cliente, código ERP) --
    # un día YA CACHEADO antes de este cambio no tiene esta clave (ver
    # gotcha arriba, mismo patrón que c_articulo/n_vendedor).
    "c_cliente",
    "costo_unit_mon_alt", "cantidad", "d_grupo",
    # agregados 2026-10-19 para Otros Análisis -> Por Cliente/SKU/Vendedor
    # (replica de Operaciones_de_Ventas.xlsx). Un día YA CACHEADO antes de
    # este cambio no tiene estas claves (vuelven None) -- si se nota algún
    # Cód./Vendedor vacío en un mes cerrado viejo, purgar CACHE_DIR en el VPS
    # para forzar la rebajada con el campo nuevo (ver docstring del módulo).
    # "d_articulo" se agregó recién (faltaba en la lista original, por eso
    # ventas_por_sku/ventas_por_vendedor mostraban siempre "Sin artículo").
    "c_articulo", "d_articulo", "n_vendedor",
    # agregado 2026-10-19 para Sales Performance (snap.py) -> clasificar
    # Colome Hotel / Colome Visitor Center / Cafayate Visitor Center.
    "d_centro_costo",
    # agregado 2026-11-02 (pedido de Ariel Culasso vía Ezequiel, Otros
    # Análisis -> Por Cliente): "descuento comercial" por línea. `m_desc_total`
    # (NO `pc_desc_uno/dos/...`, que son tasas % de escalones de descuento,
    # muchas veces en 0 aunque sí hubo descuento real aplicado) -- validado
    # con filas reales: m_desc_total == (precio_unit_mon_loc -
    # precio_neto_mon_loc) * cantidad, monto en ARS (misma moneda que
    # valor_mon_loc).
    "m_desc_total",
)


def _fetch_dia_remoto(dia: date) -> list[dict]:
    desde = dia.isoformat()
    hasta = (dia + timedelta(days=1)).isoformat()
    offset, limit, rows, vistos = 0, 1000, [], set()
    while True:
        url = f"{BASE}?FECHA_DESDE={desde}&FECHA_HASTA={hasta}&limit={limit}&offset={offset}"
        for intento in range(3):
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    data = json.load(r)
                break
            except Exception:
                if intento == 2:
                    raise
                time.sleep(2)
        for it in data["items"]:
            key = (it.get("id"), it.get("det_id"))
            if key in vistos:
                continue
            vistos.add(key)
            rows.append({c: it.get(c) for c in CAMPOS_USADOS})
        if not data.get("hasMore"):
            break
        offset += limit
    marcar_sync_ok()
    return rows


TTL_MES_EN_CURSO = 15 * 60  # segundos -- bajado de 6hs a 15min, pedido
# explicito de Ezequiel 2026-12-22 (mismo orden de magnitud que chakana-ventas
# contra Bejerman, TTL 180s, sin problema de carga reportado ahi)
DIAS_MARGEN_CARGA_TARDIA = 15  # ver docstring de _dia_fuera_de_margen


def _dia_fuera_de_margen(dia: date) -> bool:
    """Un día es cacheable PARA SIEMPRE recién cuando pasaron
    DIAS_MARGEN_CARGA_TARDIA días calendario desde esa fecha -- NO al
    cambiar el mes calendario (criterio viejo, pedido de Ezequiel
    2026-10-08: "si ventas vs afip ya cerró, no va a cambiar, ya por temas
    fiscales y legales"). Ese supuesto resultó falso: encontrado 2026-12-16
    reconciliando 3 comprobantes que Cruce AFIP marcaba "sin match" -- los
    3 existían en Redline, pero se habían cargado ahí días DESPUÉS de que
    su mes ya estaba cerrado y cacheado para siempre (el peor caso, 13 días
    después). Pedido explícito de Ezequiel 2026-12-16: "si AFIP te permite
    emitir un comprobante hasta 10 días para atrás, por qué nosotros no lo
    vamos a permitir" -- 15 días deja colchón sobre esos 10 de AFIP y sobre
    el peor caso real encontrado."""
    return (date.today() - dia).days > DIAS_MARGEN_CARGA_TARDIA


def _periodo_de_fila(it: dict, dia: date) -> str:
    """Mes calendario para agrupar una fila -- SIEMPRE a partir de la
    `fecha` real de la fila, nunca del día del loop (`dia`). Bug real
    encontrado 2026-10-08 reconciliando jul-ago contra Operaciones_de_Ventas
    .xlsx: el límite de fecha de ig_ventas "no es un corte limpio" (mismo
    gotcha ya documentado para el dedupe por id/det_id) -- pedir
    FECHA_DESDE=2026-08-31&FECHA_HASTA=2026-09-01 a veces devuelve además
    líneas del 1 de septiembre. Como el dedupe GLOBAL se queda con la
    PRIMERA vez que ve cada (id,det_id), esas filas de septiembre quedaban
    "vistas" durante el fetch del 31 de agosto y places quedaban agrupadas
    en el período del DÍA DEL LOOP (agosto) en vez de su mes real
    (septiembre) -- encontrado al comparar factura por factura contra el
    Excel real (15 facturas del 1/sep apareciendo como "de más" en agosto,
    exactamente la diferencia residual tras descontar FdelMotte). La
    `fecha` de la fila en sí es confiable (no es el campo `periodo` de
    cierre contable del ERP, ese sí puede estar desfasado -- ver
    neto_por_jurisdiccion) -- se parsea con un fallback al día del loop
    por si alguna vez viene vacía."""
    fecha = (it.get("fecha") or "")[:7]  # "YYYY-MM-DDTHH:..." -> "YYYY-MM"
    if len(fecha) == 7 and fecha[4] == "-":
        return fecha
    return f"{dia.year}-{dia.month:02d}"


def _fetch_dia(dia: date, forzar: bool = False) -> list[dict]:
    """Cache por día: los días que ya salieron del margen de carga tardía
    se cachean para siempre (ver `_dia_fuera_de_margen`). El día de HOY
    nunca se cachea (sigue cargándose durante la jornada). Los días dentro
    del margen (ej. recién pasados, mientras puede llegar una carga tardía
    a Redline) todavía pueden recibir comprobantes cargados tarde -- pero
    recién volver a pedirlos a la API externa EN CADA request de Panel de
    Ventas los hacía tardar ~17s solo para esos pocos días (encontrado
    2026-10-08). Se cachean igual, con un TTL corto (`TTL_MES_EN_CURSO`, 6
    horas) en vez de sin cache -- balance entre ver una carga tardía
    razonablemente rápido y no re-pegarle a la API externa en cada clic."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{dia.isoformat()}.json"
    hoy = date.today()
    es_hoy = dia == hoy
    cacheable = not es_hoy
    ttl = None if _dia_fuera_de_margen(dia) else TTL_MES_EN_CURSO
    if not forzar and cacheable and cache_file.exists():
        vencido = ttl is not None and (time.time() - cache_file.stat().st_mtime) > ttl
        if not vencido:
            return json.loads(cache_file.read_text(encoding="utf-8"))
    rows = _fetch_dia_remoto(dia)
    if cacheable:
        cache_file.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def refrescar_dia(dia: date) -> list[dict]:
    """Vuelve a pedir un día puntual a la API en vivo, sin importar si su
    caché ya estaba "cerrado para siempre", y reescribe el caché con lo que
    devuelva -- usado por Cruce AFIP como red de seguridad antes de
    reportar un comprobante como "sin match" (ver `calcular_cruce` en
    afip.py), para que una carga tardía real nunca quede escondida detrás
    de un caché viejo."""
    return _fetch_dia(dia, forzar=True)


def neto_y_cae_por_comprobante(desde: date, hasta_incl: date) -> dict[str, dict]:
    """Devuelve {cae: {neto, moneda, lineas, periodo, pv, numero, fecha}} para
    el rango [desde, hasta_incl] inclusive, bajando dia por dia con dedupe
    GLOBAL entre todos los dias (ver docstring del modulo)."""
    por_cae: dict[str, dict] = {}
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            cae = str(it.get("r_cae") or "").strip()
            es_nc = it.get("d_tipo_compro") == "NOTA CREDITO VENTA"
            if it.get("t_moneda") == "X":
                moneda, neto = "USD", float(it.get("valor_venta_mon_ext") or 0)
            else:
                moneda, neto = "ARS", float(it.get("valor_mon_loc") or 0)
            if not cae:
                # Sin CAE (ej. Facturas E) -- se indexa por PV+numero como
                # fallback para no perderlo del cruce.
                pv = (it.get("d_comprobante") or "").rsplit("PV", 1)[-1].strip() if "PV" in (it.get("d_comprobante") or "") else None
                cae = f"PVNUM:{pv}:{it.get('numero')}"
            d = por_cae.setdefault(cae, {"neto": 0.0, "moneda": moneda, "lineas": 0, "fecha": it.get("fecha")})
            d["neto"] += (-neto if es_nc else neto)
            d["lineas"] += 1
        dia += timedelta(days=1)
    return por_cae


def canales_sin_agrupante(desde: date, hasta_incl: date, mapa: dict[str, str]) -> list[dict]:
    """Cuenta filas por `d_canal_venta` (universo GRUPO_VALIDO, mismo
    alcance que Panel de Ventas, donde vive el filtro de Canal) que no
    tienen entrada en canal_agrupante_mapa (Datos Maestros) -- control
    "Canales sin agrupante" (ver controles.py), mismo patrón que
    neto_por_jurisdiccion/combos_sin_clasificar: si aparece un canal nuevo
    en Redline, tiene que saltar acá para que el admin lo clasifique."""
    conteo: dict[str, int] = {}
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            if it.get("d_grupo") != GRUPO_VALIDO:
                continue
            canal = (it.get("d_canal_venta") or "").strip()
            if not canal or canal in mapa:
                continue
            conteo[canal] = conteo.get(canal, 0) + 1
        dia += timedelta(days=1)
    return [{"canal_venta": c, "filas": n} for c, n in sorted(conteo.items(), key=lambda x: -x[1])]


def neto_por_jurisdiccion(desde: date, hasta_incl: date) -> list[dict]:
    """Ventas por periodo (mes calendario) + provincia del comprobante
    (`n_provincia`, la provincia de IIBB real no existe como campo separado
    en ig_ventas como en el ERP de Chakana -- se usa esta como equivalente),
    separado por moneda (ars/usd). Misma metodologia validada que
    neto_y_cae_por_comprobante (bajada dia por dia + dedupe GLOBAL).

    IMPORTANTE: el periodo se calcula del DIA CALENDARIO que se esta
    iterando (`dia`), NUNCA del campo `periodo` que trae cada fila de
    ig_ventas -- ese campo es de cierre/disponibilidad contable del ERP
    origen y puede NO coincidir con el mes calendario real de la fecha del
    comprobante (confirmado 2026-10-07: filas con fecha 30/09 traen
    periodo="2026-10"). Usar el campo de la fila hacia que un filtro por
    2026-09 mostrara comprobantes de octubre.

    NO sacar el flip de signo de Notas de Crédito acá (investigado
    2026-10-19 al corregir el bug real de snap.py/_lineas_vinos, que SÍ
    tenían doble-signo dentro del universo VINOS **): este función cubre
    el universo COMPLETO (todos los grupos, sin filtrar VINOS), y ahí el
    flip SÍ hace falta -- comprobado sacándolo y recalculando el Cruce AFIP
    completo con la misma lógica: el error contra AFIP real pasaba de
    $0,74 a ~$180M. El campo viene pre-firmado para NC solo DENTRO de
    VINOS, no en los demás grupos (INSUMOS/SERVICIOS/etc) -- no tocar."""
    acc: dict[tuple[str, str], dict[str, float]] = {}
    filas: dict[tuple[str, str], int] = {}
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            es_nc = it.get("d_tipo_compro") == "NOTA CREDITO VENTA"
            periodo = _periodo_de_fila(it, dia)
            jurisdiccion = it.get("n_provincia") or "Otro País"
            if it.get("t_moneda") == "X":
                bucket, neto = "usd", float(it.get("valor_venta_mon_ext") or 0)
            else:
                bucket, neto = "ars", float(it.get("valor_mon_loc") or 0)
            if es_nc:
                neto = -neto
            k = (periodo, jurisdiccion)
            d = acc.setdefault(k, {"ars": 0.0, "usd": 0.0})
            d[bucket] += neto
            filas[k] = filas.get(k, 0) + 1
        dia += timedelta(days=1)
    out = [
        {"periodo": p, "jurisdiccion": j, "filas": filas[(p, j)], **{kk: round(vv, 2) for kk, vv in v.items()}}
        for (p, j), v in acc.items()
    ]
    out.sort(key=lambda r: (r["periodo"], r["jurisdiccion"]))
    return out


# Dimensiones y mapeo de campos de Panel de Ventas / Ventas por Región --
# mismo esquema dims/facts que ya consumía el mock estático (ver
# fuentes-mock-app/extraer_datos_api.py, NO USAR ese script: pagina por mes
# completo, bug ya resuelto acá con bajada día a día + dedupe global).
DIMS_PANEL = ["periodo", "mercado", "categoria", "canal", "zona", "pais", "provincia", "brand", "producto", "cliente"]
CAMPOS_PANEL = ["d_oficina", "d_categoria", "d_canal_venta", "d_zona_comercial",
                "d_pais", "n_provincia", "d_rubro", "d_marca", "n_cliente"]


PANEL_AGG_CACHE = CACHE_DIR.parent / "panel_ventas_agg_cerrado.json"


def _agregado_crudo_panel(desde: date, hasta_incl: date) -> dict[tuple, list[float]]:
    """Agregado {(periodo, mercado_raw, ..., cliente_raw): [usd,cajas,ars,mg]}
    con claves en VALORES CRUDOS (no códigos) -- separado de
    facts_panel_ventas() para poder cachear en disco el agregado de los
    meses ya cerrados (ver PANEL_AGG_CACHE) sin mezclar la codificación de
    dims entre el bloque cacheado y el bloque en vivo del mes en curso."""
    if hasta_incl < desde:
        return {}
    agg: dict[tuple, list[float]] = {}
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            if it.get("d_grupo") != GRUPO_VALIDO:
                continue
            # periodo = mes calendario del DIA que se esta iterando, NUNCA el
            # campo `periodo` de la fila (mismo bug ya documentado en
            # neto_por_jurisdiccion: ese campo es de cierre contable del ERP
            # y puede no coincidir con el mes real de `fecha`).
            periodo = _periodo_de_fila(it, dia)
            k = (periodo,) + tuple(str(it.get(c) or "").strip() for c in CAMPOS_PANEL)
            usd = float(it.get("valor_venta_mon_alt") or 0)
            cajas = float(it.get("cantidad_cajas9l") or 0)
            ars = float(it.get("valor_mon_loc") or 0)
            costo_usd = float(it.get("costo_unit_mon_alt") or 0) * float(it.get("cantidad") or 0)
            a = agg.setdefault(k, [0.0, 0.0, 0.0, 0.0])
            a[0] += usd
            a[1] += cajas
            a[2] += ars
            a[3] += usd - costo_usd
        dia += timedelta(days=1)
    return agg


def facts_panel_ventas(desde: date, hasta_incl: date, pais_zona_override: dict[str, str] | None = None) -> dict:
    """{dims, facts} para Panel de Ventas / Ventas por Región. `facts` es una
    lista de filas [cod_periodo, cod_mercado, ..., cod_cliente, usd, cajas,
    ars, mg] -- cada dimensión se codifica a un índice entero sobre la lista
    `dims[<nombre>]`, igual que el mock original, para que el frontend
    (app.js portado del mock) no tenga que cambiar.

    `pais_zona_override` (2026-11-03, pedido explícito de Ezequiel: "quiero
    que crees una tabla en datos maestros que sea la regla para esta hoja
    [que Alemania entra en EUROPE]... si ariel culasso quiere hacer un
    cambio de region en un pais lo va a poder editar desde datos
    maestros"): `zona` (`d_zona_comercial`) viene 100% crudo del ERP --
    ninguna regla nuestra decide que Alemania cae en "EUROPE" (confirmado
    en vivo). Este dict opcional ({pais: zona}, de `datos_maestros.py::
    get_pais_zona_map()`) REEMPLAZA la zona de cada fila según su país,
    aplicado ACÁ (antes de codificar a `dims`/`facts`) para que corra para
    Panel de Ventas, Ventas por Región y el Agrupante de Región a la vez,
    sin tocar el cache de agregado crudo (`PANEL_AGG_CACHE` sigue
    guardando la zona CRUDA -- el override se aplica fresco en cada
    request, así que editar la tabla no requiere invalidar ningún cache).

    Performance (2026-10-08): el agregado de los meses YA CERRADOS no puede
    cambiar más (criterio propio de Panel de Ventas, por mes calendario --
    NO usa el margen de carga tardía de días de `_dia_fuera_de_margen`,
    pensado para Cruce AFIP; confirmado por Ezequiel: "si ventas vs afip ya
    cerró, no va a cambiar, ya por temas fiscales y legales"), así que ese
    bloque se cachea COMPLETO (ya agregado, no las filas crudas) en
    `PANEL_AGG_CACHE` -- recalcularlo desde cero con ~400 días cacheados en
    disco tardaba ~19s en cada request (123 MB de JSON por-día a releer).
    Solo el mes EN CURSO se recalcula en vivo en cada request (pocos días,
    rápido). El cache de meses cerrados se invalida solo (se recalcula una
    vez) cuando cambia el límite de "cerrado" -- es decir, una vez por mes,
    la primera vez que se pide después de que cerró uno nuevo."""
    hoy = date.today()
    inicio_mes_actual = date(hoy.year, hoy.month, 1)
    cerrado_hasta = min(hasta_incl, inicio_mes_actual - timedelta(days=1))

    agg_cerrado: dict[tuple, list[float]] = {}
    if cerrado_hasta >= desde:
        cache_valido = False
        if PANEL_AGG_CACHE.exists():
            try:
                cached = json.loads(PANEL_AGG_CACHE.read_text(encoding="utf-8"))
                if cached.get("desde") == desde.isoformat() and cached.get("hasta") == cerrado_hasta.isoformat():
                    agg_cerrado = {tuple(k.split("\x1f")): v for k, v in cached["agg"].items()}
                    cache_valido = True
            except Exception:
                pass
        if not cache_valido:
            agg_cerrado = _agregado_crudo_panel(desde, cerrado_hasta)
            PANEL_AGG_CACHE.parent.mkdir(parents=True, exist_ok=True)
            PANEL_AGG_CACHE.write_text(json.dumps({
                "desde": desde.isoformat(), "hasta": cerrado_hasta.isoformat(),
                "agg": {"\x1f".join(k): v for k, v in agg_cerrado.items()},
            }), encoding="utf-8")

    desde_vivo = max(desde, inicio_mes_actual)
    agg_vivo = _agregado_crudo_panel(desde_vivo, hasta_incl) if desde_vivo <= hasta_incl else {}

    agg_crudo: dict[tuple, list[float]] = dict(agg_cerrado)
    for k, v in agg_vivo.items():
        a = agg_crudo.setdefault(k, [0.0, 0.0, 0.0, 0.0])
        for i in range(4):
            a[i] += v[i]

    valores: dict[str, dict[str, int]] = {d: {} for d in DIMS_PANEL}

    def _code(d: str, v: str) -> int:
        m = valores[d]
        if v not in m:
            m[v] = len(m)
        return m[v]

    idx_zona = DIMS_PANEL.index("zona")
    idx_pais = DIMS_PANEL.index("pais")
    facts = []
    for k, v in agg_crudo.items():
        if pais_zona_override:
            nueva_zona = pais_zona_override.get(k[idx_pais])
            if nueva_zona:
                k = k[:idx_zona] + (nueva_zona,) + k[idx_zona + 1:]
        cods = [_code(d, val) for d, val in zip(DIMS_PANEL, k)]
        facts.append(cods + [round(x, 2) for x in v])

    dims = {d: [v for v, _ in sorted(m.items(), key=lambda kv: kv[1])] for d, m in valores.items()}
    return {"dims": dims, "facts": facts}


def filas_auditoria(desde: date, hasta_incl: date):
    """Generador línea a línea para la hoja Auditoría (regla de oro #33).

    Filtra por TIPOS_VALIDOS (solo comprobantes validados con AFIP: Facturas
    Venta, Nota de Crédito Venta, Nota de Débito Venta) -- pedido explícito
    de Ariel/Ezequiel 2026-10-09 tras la primera revisión: notas de pedido,
    remitos y cualquier otro tipo de comprobante NO son venta y no tienen
    que aparecer acá. Sí se mantiene SIN filtrar el GRUPO_VALIDO ("VINOS **")
    que aplica Panel de Ventas -- Auditoría audita el 100% de lo facturado
    real (VINOS+INSUMOS+SERVICIOS), no solo lo que la empresa llama "Ventas"
    en el panel, para poder respaldar también el desglose por grupo de Otros
    Análisis.

    Mismo dedupe GLOBAL por (id, det_id) y mismo cálculo de `periodo` real
    (mes calendario de `fecha`, no el campo `periodo` de cierre contable del
    ERP) que el resto del módulo -- ver docstrings de neto_por_jurisdiccion y
    _periodo_de_fila."""
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            yield {**it, "periodo_real": _periodo_de_fila(it, dia)}
        dia += timedelta(days=1)


DESGLOSE_AGG_CACHE = CACHE_DIR.parent / "otros_analisis_agg_cerrado.json"


def _agregado_crudo_desglose(desde: date, hasta_incl: date) -> dict[tuple[str, str], dict[str, float]]:
    """Agregado {(periodo, grupo): {ars, usd}} -- separado de
    desglose_por_grupo() para poder cachear en disco el agregado de los
    meses ya cerrados, mismo patrón que _agregado_crudo_panel().

    NO sacar el flip de signo de Notas de Crédito acá -- mismo motivo que
    neto_por_jurisdiccion (ver su docstring): esta función agrupa TODOS los
    grupos (VINOS/INSUMOS/SERVICIOS), y el flip solo es redundante DENTRO
    de VINOS (que ya viene pre-firmado) -- en los demás grupos hace falta,
    comprobado contra el Cruce AFIP real."""
    if hasta_incl < desde:
        return {}
    acc: dict[tuple[str, str], dict[str, float]] = {}
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            es_nc = it.get("d_tipo_compro") == "NOTA CREDITO VENTA"
            periodo = _periodo_de_fila(it, dia)
            grupo = it.get("d_grupo") or "Sin grupo"
            if it.get("t_moneda") == "X":
                bucket, neto = "usd", float(it.get("valor_venta_mon_ext") or 0)
            else:
                bucket, neto = "ars", float(it.get("valor_mon_loc") or 0)
            if es_nc:
                neto = -neto
            k = (periodo, grupo)
            d = acc.setdefault(k, {"ars": 0.0, "usd": 0.0})
            d[bucket] += neto
        dia += timedelta(days=1)
    return acc


def desglose_por_grupo(desde: date, hasta_incl: date) -> list[dict]:
    """Otros Análisis -> desglose por `d_grupo` (VINOS/INSUMOS/SERVICIOS),
    por período y moneda -- a diferencia de facts_panel_ventas() acá NO se
    filtra por GRUPO_VALIDO, es el 100% de las líneas que concilian con
    AFIP (mismo universo que neto_y_cae_por_comprobante). Pedido explícito
    de Ezequiel 2026-10-08: mostrar la diferencia entre "Ventas" (solo vino,
    lo que ve Panel de Ventas) y el total facturado real.

    Performance (2026-10-16): mismo bug que facts_panel_ventas() tenía antes
    de optimizarse -- recalculaba el agregado desde cero releyendo ~410 días
    cacheados en disco en CADA request ("se pone pesado" al entrar a Otros
    Análisis). Mismo fix: los meses ya cerrados se agregan una sola vez y se
    cachean en DESGLOSE_AGG_CACHE; solo el mes en curso se recalcula en vivo."""
    hoy = date.today()
    inicio_mes_actual = date(hoy.year, hoy.month, 1)
    cerrado_hasta = min(hasta_incl, inicio_mes_actual - timedelta(days=1))

    acc_cerrado: dict[tuple[str, str], dict[str, float]] = {}
    if cerrado_hasta >= desde:
        cache_valido = False
        if DESGLOSE_AGG_CACHE.exists():
            try:
                cached = json.loads(DESGLOSE_AGG_CACHE.read_text(encoding="utf-8"))
                if cached.get("desde") == desde.isoformat() and cached.get("hasta") == cerrado_hasta.isoformat():
                    acc_cerrado = {tuple(k.split("\x1f")): v for k, v in cached["agg"].items()}
                    cache_valido = True
            except Exception:
                pass
        if not cache_valido:
            acc_cerrado = _agregado_crudo_desglose(desde, cerrado_hasta)
            DESGLOSE_AGG_CACHE.parent.mkdir(parents=True, exist_ok=True)
            DESGLOSE_AGG_CACHE.write_text(json.dumps({
                "desde": desde.isoformat(), "hasta": cerrado_hasta.isoformat(),
                "agg": {"\x1f".join(k): v for k, v in acc_cerrado.items()},
            }), encoding="utf-8")

    desde_vivo = max(desde, inicio_mes_actual)
    acc_vivo = _agregado_crudo_desglose(desde_vivo, hasta_incl) if desde_vivo <= hasta_incl else {}

    acc: dict[tuple[str, str], dict[str, float]] = {k: dict(v) for k, v in acc_cerrado.items()}
    for k, v in acc_vivo.items():
        d = acc.setdefault(k, {"ars": 0.0, "usd": 0.0})
        d["ars"] += v["ars"]
        d["usd"] += v["usd"]

    out = [
        {"periodo": p, "grupo": g, **{kk: round(vv, 2) for kk, vv in v.items()}}
        for (p, g), v in acc.items()
    ]
    out.sort(key=lambda r: (r["periodo"], r["grupo"]))
    return out


def _lineas_vinos(desde: date, hasta_incl: date):
    """Generador de líneas filtradas a TIPOS_VALIDOS + GRUPO_VALIDO ("VINOS
    **", mismo universo de "Ventas" que Panel de Ventas). Pensado para un
    rango de UN SOLO MES (como jurisdiccion.py): no usa el cache de
    agregado-cerrado de facts_panel_ventas/desglose_por_grupo porque el
    costo de recalcular un mes solo (días por mes, no ~400 días de
    historial) ya es bajo.

    BUG REAL corregido 2026-10-19 (mismo hallazgo que en snap.py --
    Ezequiel: "1695 hoja vs 1676 hoja de ventas, no coincide la venta en
    dolares"): antes este generador devolvía un `signo` (-1 para Notas de
    Crédito) para que cada consumidor lo multiplicara contra
    cantidad/cajas/importe/costo -- pero esos campos YA VIENEN CON SIGNO
    NEGATIVO de la API de Redline para una Nota de Crédito (verificado con
    filas reales). Multiplicar otra vez por -1 convertía la Nota de
    Crédito en venta positiva en vez de restarla, inflando Por
    Cliente/SKU/Vendedor -- confirmado comparando el total ARS de Por
    Cliente contra el total ARS (correcto) de Panel de Ventas para el
    mismo rango: Por Cliente daba ~14M ARS de más sobre jul-sep 2026. Se
    saca el `signo` del generador -- los consumidores usan los campos tal
    cual vienen.

    SEGUNDO BUG REAL corregido 2026-10-20 (Ezequiel: "para los 3 primeros
    meses la venta dice 1676 vs 1685", snap vs Panel de Ventas tras sacar
    FdelMotte de los dos lados -- la diferencia de USD 8,63k persistía):
    este generador no tenía el fix de "corte de fecha no limpio" que
    `_periodo_de_fila` ya aplicaba para Panel de Ventas/jurisdiccion desde
    el 2026-10-08 (ver su docstring). Confirmado con el fetch real del
    30/09/2026: la API devuelve 87 líneas con fecha real 30/09 Y 80 líneas
    MÁS con fecha real 01/10 (USD 8,625k) -- Panel de Ventas las reubica en
    octubre vía `_periodo_de_fila`, pero este generador las entregaba todas
    tal cual venían, inflando el mes pedido con ventas del día siguiente.
    Se filtra acá por la `fecha` REAL de la fila (nunca el día del loop)
    para que TODO consumidor de `_lineas_vinos` (snap, Otros Análisis) quede
    corregido de una sola vez, sin tener que reimplementar el fix por su
    cuenta."""
    vistos_global = set()
    dia = desde
    while dia <= hasta_incl:
        for it in _fetch_dia(dia):
            key = (it.get("id"), it.get("det_id"))
            if key in vistos_global:
                continue
            vistos_global.add(key)
            if it.get("d_tipo_compro") not in TIPOS_VALIDOS:
                continue
            if it.get("d_grupo") != GRUPO_VALIDO:
                continue
            fecha_real = (it.get("fecha") or "")[:10]
            if len(fecha_real) == 10:
                try:
                    if not (desde <= date.fromisoformat(fecha_real) <= hasta_incl):
                        continue
                except ValueError:
                    pass
            yield it
        dia += timedelta(days=1)


def ventas_por_cliente(desde: date, hasta_incl: date) -> list[dict]:
    """Otros Análisis -> Por Cliente (replica de Operaciones_de_Ventas.xlsx,
    hoja "Por Cliente"). Filas planas Vendedor/Canal/Cliente -- el frontend
    arma el ranking (ordenado por Venta Neta) y segmenta por Vendedor o
    Canal (pedido de Ariel Culasso vía Ezequiel 2026-11-02, reemplaza el
    agrupado fijo por Vendedor del diseño anterior).

    "Descuento Comercial" agregado el mismo día (antes "% Desc C" se omitía
    por pedido explícito de Ezequiel 2026-10-19: "no hay un campo 1 a 1...
    no vale la pena estimarlo sin validar la fórmula con Ariel" -- Ariel
    ahora lo pidió directamente, y se encontró el campo real: `m_desc_total`,
    validado contra `(precio_unit_mon_loc - precio_neto_mon_loc) * cantidad`
    fila por fila, nunca los `pc_desc_*` que vienen en 0 aunque sí hubo
    descuento real)."""
    acc: dict[tuple[str, str, str], list[float]] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        vendedor = it.get("n_vendedor") or "Sin vendedor"
        canal = it.get("d_canal_venta") or "Sin canal"
        cliente = it.get("n_cliente") or "Sin cliente"
        a = acc.setdefault((vendedor, canal, cliente), [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cantidad = float(it.get("cantidad") or 0)
        a[0] += float(it.get("cantidad_cajas9l") or 0)
        a[1] += cantidad
        a[2] += float(it.get("valor_mon_loc") or 0)
        a[3] += float(it.get("valor_venta_mon_alt") or 0)
        a[4] += float(it.get("costo_unit_mon_alt") or 0) * cantidad
        a[5] += float(it.get("m_desc_total") or 0)
    out = []
    for (vendedor, canal, cliente), (cajas, cantidad, ars, usd, costo_usd, descuento) in acc.items():
        mg_pct = (usd - costo_usd) / usd if usd else 0.0
        out.append({
            "vendedor": vendedor, "canal": canal, "cliente": cliente,
            "cajas": round(cajas, 4), "cantidad": round(cantidad, 2),
            "ars": round(ars, 2), "descuento": round(descuento, 2),
            "mg_pct": round(mg_pct, 6),
        })
    out.sort(key=lambda r: -r["ars"])
    return out


def maestro_clientes(desde: date, hasta_incl: date) -> list[dict]:
    """Maestro de Clientes (código ERP + nombre) para consumo de otros
    proyectos (pedido 2026-12-21, Ezequiel vía agente de Colomé-Producción:
    armar una herramienta interna que necesita este maestro). Mismo universo
    que `ventas_por_cliente` (VINOS **, vía `_lineas_vinos`) -- NO incluye
    CUIT/razón social: ig_ventas no trae esos campos, solo están en
    `afip_comprobantes` (carga manual mensual, cobertura parcial), así que
    se descartó esa fuente para este maestro."""
    vistos: dict[str, str] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        codigo = str(it.get("c_cliente") or "").strip()
        if not codigo:
            continue
        vistos[codigo] = it.get("n_cliente") or "Sin cliente"
    return [
        {"c_cliente": codigo, "n_cliente": nombre}
        for codigo, nombre in sorted(vistos.items(), key=lambda kv: kv[1])
    ]


def ventas_por_sku(desde: date, hasta_incl: date) -> list[dict]:
    """Otros Análisis -> Por SKU (replica de Operaciones_de_Ventas.xlsx,
    hoja "Por SKU"): filas Rubro/Artículo/Oficina (MERCADO EXTERNO/INTERNO).
    Filas planas, el frontend arma el ranking de productos.

    Rediseñado 2026-11-02 (pedido de Ariel Culasso vía Ezequiel, "sí, tal
    cual lo pide"): Rubro ("Marca") y Oficina ("Mercado") pasan a ser
    segmentadores (filtros) en vez de columna fija/pivot -- se agregan
    `cantidad`/`ars`/`descuento` (antes esta hoja solo traía Cajas9l/%MG,
    sin Venta Neta/Descuento ni Precio Promedio, que el frontend calcula
    como `ars / cajas`). Mismo campo real de descuento que Por Cliente
    (`m_desc_total`, ver su docstring en `ventas_por_cliente`)."""
    acc: dict[tuple[str, str, str, str], list[float]] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        k = (
            it.get("d_rubro") or "Sin rubro",
            it.get("c_articulo") or "",
            it.get("d_articulo") or "Sin artículo",
            it.get("d_oficina") or "Sin oficina",
        )
        a = acc.setdefault(k, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cantidad = float(it.get("cantidad") or 0)
        a[0] += float(it.get("cantidad_cajas9l") or 0)
        a[1] += cantidad
        a[2] += float(it.get("valor_mon_loc") or 0)
        a[3] += float(it.get("valor_venta_mon_alt") or 0)
        a[4] += float(it.get("costo_unit_mon_alt") or 0) * cantidad
        a[5] += float(it.get("m_desc_total") or 0)
    out = []
    for (rubro, c_articulo, d_articulo, oficina), (cajas, cantidad, ars, usd, costo_usd, descuento) in acc.items():
        mg_pct = (usd - costo_usd) / usd if usd else 0.0
        out.append({
            "rubro": rubro, "c_articulo": c_articulo, "d_articulo": d_articulo,
            "oficina": oficina, "cajas": round(cajas, 4), "cantidad": round(cantidad, 2),
            "ars": round(ars, 2), "descuento": round(descuento, 2),
            "mg_pct": round(mg_pct, 6),
        })
    out.sort(key=lambda r: -r["ars"])
    return out


def ventas_por_vendedor(desde: date, hasta_incl: date) -> list[dict]:
    """Otros Análisis -> Por Vendedor (replica de Operaciones_de_Ventas.xlsx,
    hoja "Por vendedor"): filas Rubro/Artículo, columna pivot = Vendedor,
    métricas Cajas9l, Venta Neta (ARS), Descuento Comercial y %MG. Filas
    planas, el frontend pivotea vendedor a columna y sub-totaliza por rubro.

    `periodo` (YYYY-MM) agregado a la clave 2026-11-02 (pedido de Ariel
    Culasso vía Ezequiel: "la vista puede ser acumulativa... con un drill
    down poder ver la tendencia por el periodo seleccionado") -- la vista
    acumulada (todo el rango) sigue sumando estas filas sin filtrar por
    período, pero el frontend puede reagrupar por `periodo` para el
    drill-down de tendencia de un vendedor puntual, sin pedir un endpoint
    aparte. `descuento` = `m_desc_total` (mismo campo que Por Cliente/SKU,
    ver docstring de `ventas_por_cliente`).

    `cajas` agregado 2026-11-03 (pedido explícito de Ezequiel: "sigue sin
    reemplazar cant. por caja de 9" -- la columna "Cant." de esta vista
    mostraba `cantidad`, unidades sueltas, NO comparable entre productos
    de distinto formato de botella; mismo motivo por el que el drill-down
    de este mismo día pasó a usar Cajas9l en vez de Cantidad, ver
    `ventas_cliente_por_marca_producto`). `cantidad` se deja en la
    respuesta por compatibilidad (nadie más la consume hoy), pero el
    frontend ya no la muestra."""
    acc: dict[tuple[str, str, str, str, str], list[float]] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        k = (
            it.get("d_rubro") or "Sin rubro",
            it.get("c_articulo") or "",
            it.get("d_articulo") or "Sin artículo",
            it.get("n_vendedor") or "Sin vendedor",
            it.get("periodo") or "",
        )
        a = acc.setdefault(k, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cantidad = float(it.get("cantidad") or 0)
        a[0] += cantidad
        a[1] += float(it.get("cantidad_cajas9l") or 0)
        a[2] += float(it.get("valor_mon_loc") or 0)
        a[3] += float(it.get("valor_venta_mon_alt") or 0)
        a[4] += float(it.get("costo_unit_mon_alt") or 0) * cantidad
        a[5] += float(it.get("m_desc_total") or 0)
    out = []
    for (rubro, c_articulo, d_articulo, vendedor, periodo), (cantidad, cajas, ars, usd, costo_usd, descuento) in acc.items():
        mg_pct = (usd - costo_usd) / usd if usd else 0.0
        out.append({
            "rubro": rubro, "c_articulo": c_articulo, "d_articulo": d_articulo,
            "vendedor": vendedor, "periodo": periodo, "cantidad": round(cantidad, 2),
            "cajas": round(cajas, 4),
            "ars": round(ars, 2), "descuento": round(descuento, 2),
            "mg_pct": round(mg_pct, 6),
        })
    out.sort(key=lambda r: (r["rubro"], r["d_articulo"], r["vendedor"], r["periodo"]))
    return out


def ventas_cliente_por_marca_producto(desde: date, hasta_incl: date, cliente: str) -> list[dict]:
    """Otros Análisis -> Por Cliente: drill-down al hacer click en un
    cliente (2026-11-03, pedido explícito de Ezequiel: "el drill-down, no
    tiene que ser por factura, tiene que ser por marca - producto" --
    reemplaza el popup de composición por factura que tenía Por Cliente
    desde el 2026-11-02. Mismo día, Por SKU y Por Vendedor también
    dejaron la apertura por factura -- ver `ventas_producto_por_cliente`
    más abajo; `detalle_por_factura`/`/detalle-facturas` se sacaron del
    todo por no tener ya ningún consumidor).

    Agrega SOLO las líneas de `cliente` por (Marca=`d_rubro`, c_articulo,
    d_articulo) -- mismo campo real de descuento (`m_desc_total`) y mismo
    criterio de `mg_pct` que `ventas_por_sku` (ver su docstring)."""
    acc: dict[tuple[str, str, str], list[float]] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        if (it.get("n_cliente") or "Sin cliente") != cliente:
            continue
        k = (
            it.get("d_rubro") or "Sin marca",
            it.get("c_articulo") or "",
            it.get("d_articulo") or "Sin artículo",
        )
        a = acc.setdefault(k, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cantidad = float(it.get("cantidad") or 0)
        a[0] += float(it.get("cantidad_cajas9l") or 0)
        a[1] += cantidad
        a[2] += float(it.get("valor_mon_loc") or 0)
        a[3] += float(it.get("valor_venta_mon_alt") or 0)
        a[4] += float(it.get("costo_unit_mon_alt") or 0) * cantidad
        a[5] += float(it.get("m_desc_total") or 0)
    out = []
    for (marca, c_articulo, d_articulo), (cajas, cantidad, ars, usd, costo_usd, descuento) in acc.items():
        mg_pct = (usd - costo_usd) / usd if usd else 0.0
        out.append({
            "marca": marca, "c_articulo": c_articulo, "d_articulo": d_articulo,
            "cajas": round(cajas, 4), "cantidad": round(cantidad, 2),
            "ars": round(ars, 2), "descuento": round(descuento, 2),
            "mg_pct": round(mg_pct, 6),
        })
    out.sort(key=lambda r: -r["ars"])
    return out


def ventas_producto_por_cliente(desde: date, hasta_incl: date, c_articulo: str, *, vendedor: str | None = None) -> list[dict]:
    """Otros Análisis -> Por SKU / Por Vendedor: drill-down al hacer click
    en un artículo (2026-11-03, pedido explícito de Ezequiel -- Por SKU:
    "por sku, tenemos que aplicar el mismo criterio. el drill down es por
    cliente, no por factura"; Por Vendedor, mismo día: "por ultimo, por
    vendedor, no hagas la apertura por factura" -- confirmado que el
    reemplazo es el mismo desglose por Cliente, no sacar la apertura del
    todo). Mismo criterio que `ventas_cliente_por_marca_producto` pero al
    revés: ahí se fija el cliente y se desglosa por producto, acá se fija
    el producto (+ opcionalmente vendedor) y se desglosa por cliente.

    Agrega las líneas de `c_articulo` (y de `vendedor` si se pasa, para la
    celda vendedor×artículo de Por Vendedor) por cliente -- mismo campo
    real de descuento (`m_desc_total`) y mismo criterio de `mg_pct` que
    `ventas_por_sku`/`ventas_cliente_por_marca_producto`."""
    acc: dict[str, list[float]] = {}
    for it in _lineas_vinos(desde, hasta_incl):
        if (it.get("c_articulo") or "") != c_articulo:
            continue
        if vendedor is not None and (it.get("n_vendedor") or "Sin vendedor") != vendedor:
            continue
        cliente = it.get("n_cliente") or "Sin cliente"
        a = acc.setdefault(cliente, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cantidad = float(it.get("cantidad") or 0)
        a[0] += float(it.get("cantidad_cajas9l") or 0)
        a[1] += cantidad
        a[2] += float(it.get("valor_mon_loc") or 0)
        a[3] += float(it.get("valor_venta_mon_alt") or 0)
        a[4] += float(it.get("costo_unit_mon_alt") or 0) * cantidad
        a[5] += float(it.get("m_desc_total") or 0)
    out = []
    for cliente, (cajas, cantidad, ars, usd, costo_usd, descuento) in acc.items():
        mg_pct = (usd - costo_usd) / usd if usd else 0.0
        out.append({
            "cliente": cliente,
            "cajas": round(cajas, 4), "cantidad": round(cantidad, 2),
            "ars": round(ars, 2), "descuento": round(descuento, 2),
            "mg_pct": round(mg_pct, 6),
        })
    out.sort(key=lambda r: -r["ars"])
    return out


