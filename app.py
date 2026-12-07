"""
Almacén Universitario de Ciencias – Inventario y Préstamos
==========================================================

Servidor Flask + SQLite que expone una API JSON y sirve la interfaz web.

Módulos
-------
  M1  Inventario unificado ........ /api/articulos
  M2  Prestatarios ................ /api/usuarios
  M3  Solicitudes de práctica ..... /api/solicitudes
  M4  Entregas y devoluciones ..... /api/prestamos, /api/adeudos
  --  Parámetros del sistema ...... /api/parametros

Reglas de negocio que se validan SIEMPRE en el servidor (aunque la
interfaz web no las valide, ninguna petición puede saltárselas):

  1. No se entrega/solicita más de la existencia disponible.
  2. Los equipos de medición u ópticos no pueden traslaparse en horario
     en una misma fecha.
  3. Ninguna existencia puede quedar negativa (validación + CHECK en BD)
     y se emite alerta cuando un artículo llega o baja de su mínimo.
  4. Una devolución Dañado/Faltante genera un adeudo y la unidad no
     regresa a la existencia disponible (además se descuenta del total).
  5. Un usuario con adeudo activo no puede recibir nuevos préstamos.
  6. Las terceras personas requieren responsable académico e institución.
  7. Existencia mínima por defecto, plazos, horario de servicio, etc. se
     leen de la tabla parametros_sistema.

Todas las operaciones que modifican existencias se hacen dentro de una
transacción "BEGIN IMMEDIATE": si cualquier validación falla, no se
guarda nada (todo o nada).
"""

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from flask import Flask, g, jsonify, render_template, request

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

app = Flask(__name__)
app.config["DATABASE"] = os.environ.get("ALMACEN_DB", os.path.join(BASE_DIR, "almacen.db"))
app.json.ensure_ascii = False   # acentos legibles en las respuestas JSON
app.json.sort_keys = False

CATEGORIAS = ("reactivo", "cristaleria", "equipo_biologia", "equipo_fisica")
SUBTIPOS = ("general", "medicion", "optico")
SUBTIPOS_CON_HORARIO = ("medicion", "optico")
TIPOS_USUARIO = ("estudiante", "docente", "externo")
FORMAS_LIQUIDACION = ("reposicion", "pago", "condonacion")
HORA_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CORREO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EPS = 1e-9  # tolerancia para comparar cantidades decimales (mL, g)


# ---------------------------------------------------------------------------
# Errores de la API: siempre responden JSON {"ok": false, "error", "detalles"}
# ---------------------------------------------------------------------------
class ErrorAPI(Exception):
    status = 400

    def __init__(self, mensaje, detalles=None, status=None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.detalles = detalles or []
        if status:
            self.status = status


class ErrorValidacion(ErrorAPI):
    """Datos mal formados o faltantes (HTTP 400)."""
    status = 400


class ErrorNoEncontrado(ErrorAPI):
    """El registro solicitado no existe (HTTP 404)."""
    status = 404


class ErrorRegla(ErrorAPI):
    """Los datos son válidos pero violan una regla de negocio (HTTP 409)."""
    status = 409


@app.errorhandler(ErrorAPI)
def _manejar_error_api(e):
    return jsonify(ok=False, error=e.mensaje, detalles=e.detalles), e.status


@app.errorhandler(sqlite3.IntegrityError)
def _manejar_integridad(e):
    # Última línea de defensa: las restricciones CHECK/UNIQUE de la BD.
    return jsonify(ok=False,
                   error="La operación viola una restricción de integridad de la base de datos.",
                   detalles=[str(e)]), 409


@app.errorhandler(404)
def _manejar_404(e):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error="Ruta de la API no encontrada."), 404
    return e


@app.errorhandler(405)
def _manejar_405(e):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, error="Método HTTP no permitido para esta ruta."), 405
    return e


# ---------------------------------------------------------------------------
# Base de datos
# ---------------------------------------------------------------------------
def conectar(ruta=None):
    # isolation_level=None => controlamos las transacciones manualmente.
    con = sqlite3.connect(ruta or app.config["DATABASE"], isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def get_db():
    """Una conexión por petición, guardada en flask.g."""
    if "db" not in g:
        g.db = conectar()
    return g.db


@app.teardown_appcontext
def _cerrar_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def transaccion():
    """BEGIN IMMEDIATE ... COMMIT; ante cualquier excepción hace ROLLBACK.

    IMMEDIATE toma el candado de escritura desde el inicio, así dos
    ventanillas no pueden prestar la misma última unidad al mismo tiempo.
    """
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


def inicializar_bd(ruta=None):
    """Crea (o recrea) todas las tablas y carga los datos de prueba."""
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        script = f.read()
    con = conectar(ruta)
    try:
        con.executescript(script)
    finally:
        con.close()


@app.cli.command("init-db")
def _cmd_init_db():
    """flask --app app init-db  -> reinicia la BD con datos de prueba."""
    inicializar_bd()
    print(f"Base de datos reiniciada con datos de prueba: {app.config['DATABASE']}")


# ---------------------------------------------------------------------------
# Utilidades de lectura y validación de datos de entrada
# ---------------------------------------------------------------------------
def ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hoy():
    return date.today()


def fmt(n):
    """2.0 -> '2', 2.5 -> '2.5' (para mensajes legibles)."""
    n = float(n)
    return str(int(n)) if n == int(n) else f"{n:.3f}".rstrip("0").rstrip(".")


def cuerpo_json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ErrorValidacion("Se esperaba un objeto JSON en el cuerpo de la petición.")
    return data


def leer_texto(data, campo, etiqueta, requerido=True, max_len=200):
    valor = data.get(campo)
    if valor is None:
        valor = ""
    if isinstance(valor, bool) or not isinstance(valor, (str, int, float)):
        raise ErrorValidacion(f"{etiqueta}: valor inválido.")
    valor = str(valor).strip()
    if requerido and not valor:
        raise ErrorValidacion(f"{etiqueta} es obligatorio.")
    if len(valor) > max_len:
        raise ErrorValidacion(f"{etiqueta} no debe exceder {max_len} caracteres.")
    return valor or None


def leer_numero(valor, etiqueta, entero=False, minimo=None, permitir_vacio=False):
    if valor is None or (isinstance(valor, str) and valor.strip() == ""):
        if permitir_vacio:
            return None
        raise ErrorValidacion(f"{etiqueta} es obligatorio.")
    if isinstance(valor, bool):
        raise ErrorValidacion(f"{etiqueta} debe ser numérico.")
    try:
        n = float(valor)
    except (TypeError, ValueError):
        raise ErrorValidacion(f"{etiqueta} debe ser numérico.")
    if n != n or n in (float("inf"), float("-inf")):
        raise ErrorValidacion(f"{etiqueta} debe ser un número finito.")
    if entero:
        if n != int(n):
            raise ErrorValidacion(f"{etiqueta} debe ser un número entero.")
        n = int(n)
    else:
        n = round(n, 3)
    if minimo is not None and n < minimo:
        raise ErrorValidacion(f"{etiqueta} debe ser mayor o igual a {fmt(minimo)}.")
    return n


def leer_fecha(valor, etiqueta):
    try:
        return date.fromisoformat(str(valor).strip())
    except (TypeError, ValueError):
        raise ErrorValidacion(f"{etiqueta} debe tener el formato AAAA-MM-DD.")


def leer_hora(valor, etiqueta):
    v = str(valor or "").strip()
    if len(v) == 8 and v.count(":") == 2:   # acepta HH:MM:SS
        v = v[:5]
    if not HORA_RE.match(v):
        raise ErrorValidacion(f"{etiqueta} debe tener el formato HH:MM (24 h).")
    return v


def es_verdadero(valor, por_defecto=True):
    if valor is None:
        return por_defecto
    return valor in (True, 1, "1", "true", "True", "si", "sí")


# ---------------------------------------------------------------------------
# Parámetros del sistema (regla 7)
# ---------------------------------------------------------------------------
def convertir_parametro(valor, tipo):
    if tipo == "entero":
        return int(valor)
    if tipo == "decimal":
        return float(valor)
    return valor


def parametro(clave):
    fila = get_db().execute(
        "SELECT valor, tipo FROM parametros_sistema WHERE clave = ?", (clave,)
    ).fetchone()
    if fila is None:
        raise ErrorAPI(f'Falta el parámetro "{clave}" en parametros_sistema.', status=500)
    return convertir_parametro(fila["valor"], fila["tipo"])


def validar_horario_servicio(hora_inicio, hora_fin):
    if hora_inicio >= hora_fin:
        raise ErrorValidacion("La hora de inicio debe ser anterior a la hora de término.")
    apertura, cierre = parametro("hora_apertura"), parametro("hora_cierre")
    if hora_inicio < apertura or hora_fin > cierre:
        raise ErrorRegla(
            f"El horario {hora_inicio}–{hora_fin} está fuera del horario de servicio "
            f"del almacén ({apertura}–{cierre})."
        )


# ---------------------------------------------------------------------------
# Artículos: serialización, alertas de mínimo, disponibilidad y traslapes
# ---------------------------------------------------------------------------
def articulo_a_dict(fila, minimo_default):
    d = dict(fila)
    minimo = d["existencia_minima"] if d["existencia_minima"] is not None else minimo_default
    d["minimo_efectivo"] = minimo
    d["en_uso"] = round(d["existencia_total"] - d["existencia_disponible"], 3)
    d["alerta_minimo"] = d["existencia_disponible"] <= minimo + EPS     # "llega o baja"
    d["requiere_horario"] = d["subtipo"] in SUBTIPOS_CON_HORARIO
    return d


def obtener_articulo(db, articulo_id):
    fila = db.execute("SELECT * FROM articulos WHERE id = ?", (articulo_id,)).fetchone()
    if fila is None:
        raise ErrorNoEncontrado(f"No existe el artículo con id {articulo_id}.")
    return fila


def alertas_existencia(db, articulo_ids):
    """Regla 3: alerta cuando la existencia disponible llega o baja del mínimo."""
    minimo_default = parametro("existencia_minima_default")
    alertas = []
    for aid in sorted(set(articulo_ids)):
        a = articulo_a_dict(obtener_articulo(db, aid), minimo_default)
        if a["alerta_minimo"]:
            verbo = "llegó a" if abs(a["existencia_disponible"] - a["minimo_efectivo"]) < EPS else "está por debajo de"
            alertas.append({
                "articulo_id": aid,
                "clave": a["clave"],
                "nombre": a["nombre"],
                "disponible": a["existencia_disponible"],
                "minimo": a["minimo_efectivo"],
                "mensaje": (f"ALERTA DE EXISTENCIA: «{a['nombre']}» {verbo} su existencia mínima "
                            f"(disponible {fmt(a['existencia_disponible'])} {a['unidad']}, "
                            f"mínimo {fmt(a['minimo_efectivo'])} {a['unidad']})."),
            })
    return alertas


def normalizar_items(db, items):
    """Valida la lista [{articulo_id, cantidad}], suma duplicados y carga cada artículo."""
    if not isinstance(items, list) or not items:
        raise ErrorValidacion("Debe incluir al menos un artículo.")
    acumulado = {}
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ErrorValidacion(f"Renglón {i}: formato inválido.")
        aid = leer_numero(item.get("articulo_id"), f"Renglón {i}: artículo", entero=True, minimo=1)
        cantidad = leer_numero(item.get("cantidad"), f"Renglón {i}: cantidad")
        if cantidad <= 0:
            raise ErrorValidacion(f"Renglón {i}: la cantidad debe ser mayor que cero.")
        acumulado[aid] = round(acumulado.get(aid, 0) + cantidad, 3)

    resultado = []
    for aid, cantidad in acumulado.items():
        art = obtener_articulo(db, aid)
        if not art["activo"]:
            raise ErrorRegla(f"El artículo «{art['nombre']}» está dado de baja.")
        if art["categoria"] != "reactivo" and cantidad != int(cantidad):
            raise ErrorValidacion(f"«{art['nombre']}» se presta por piezas completas (cantidad entera).")
        resultado.append((art, cantidad))
    return resultado


def errores_disponibilidad(art, cantidad):
    """Regla 1 y 3: nunca más de lo disponible (con 1 unidad, se presta 1; la 2.ª se rechaza)."""
    if cantidad > art["existencia_disponible"] + EPS:
        return [f"Existencia insuficiente de «{art['nombre']}»: se solicitan {fmt(cantidad)} "
                f"{art['unidad']} y solo hay {fmt(art['existencia_disponible'])} disponible(s)."]
    return []


def buscar_traslapes(db, articulo_id, fecha, hora_inicio, hora_fin,
                     excluir_solicitud=None):
    """Reservas que se cruzan con [hora_inicio, hora_fin) en la misma fecha.

    Dos intervalos se traslapan si  inicio_A < fin_B  y  inicio_B < fin_A.
    (10:00–12:00 y 12:00–13:00 NO se traslapan: se tocan en el borde.)
    Se consideran:
      * solicitudes de práctica pendientes o aprobadas;
      * préstamos activos con unidades aún no devueltas.
    """
    conflictos = []
    filas = db.execute(
        """SELECT s.id, s.hora_inicio, s.hora_fin, ds.cantidad, u.nombre AS usuario, s.estado
             FROM detalle_solicitud ds
             JOIN solicitudes_practica s ON s.id = ds.solicitud_id
             JOIN usuarios u ON u.id = s.docente_id
            WHERE ds.articulo_id = ? AND s.fecha_practica = ?
              AND s.estado IN ('pendiente', 'aprobada')
              AND s.hora_inicio < ? AND ? < s.hora_fin
              AND s.id <> ?""",
        (articulo_id, fecha, hora_fin, hora_inicio, excluir_solicitud or -1),
    ).fetchall()
    for f in filas:
        conflictos.append({
            "origen": f"solicitud de práctica #{f['id']} ({f['estado']})",
            "usuario": f["usuario"], "hora_inicio": f["hora_inicio"],
            "hora_fin": f["hora_fin"], "cantidad": f["cantidad"],
        })

    filas = db.execute(
        """SELECT p.id, p.hora_inicio, p.hora_fin, u.nombre AS usuario,
                  (dp.cantidad - dp.cant_bueno - dp.cant_danado - dp.cant_faltante - dp.cant_consumida) AS pendiente
             FROM detalle_prestamo dp
             JOIN prestamos p ON p.id = dp.prestamo_id
             JOIN usuarios u ON u.id = p.usuario_id
            WHERE dp.articulo_id = ? AND p.fecha_uso = ? AND p.estado = 'activo'
              AND p.hora_inicio IS NOT NULL
              AND p.hora_inicio < ? AND ? < p.hora_fin
              AND (dp.cantidad - dp.cant_bueno - dp.cant_danado - dp.cant_faltante - dp.cant_consumida) > 0""",
        (articulo_id, fecha, hora_fin, hora_inicio),
    ).fetchall()
    for f in filas:
        conflictos.append({
            "origen": f"préstamo activo #{f['id']}",
            "usuario": f["usuario"], "hora_inicio": f["hora_inicio"],
            "hora_fin": f["hora_fin"], "cantidad": f["pendiente"],
        })
    return conflictos


def errores_traslape(db, art, cantidad, fecha, hora_inicio, hora_fin, excluir_solicitud=None):
    """Regla 2: bloquea traslapes de equipos de medición u ópticos.

    modo_traslape = 'estricto'  -> cualquier cruce de horario bloquea el equipo.
    modo_traslape = 'capacidad' -> se permite si las unidades ocupadas en ese
                                   horario + las solicitadas no exceden el total.
    """
    if art["subtipo"] not in SUBTIPOS_CON_HORARIO:
        return []
    conflictos = buscar_traslapes(db, art["id"], fecha, hora_inicio, hora_fin, excluir_solicitud)
    if not conflictos:
        return []
    if parametro("modo_traslape") == "capacidad":
        ocupadas = sum(c["cantidad"] for c in conflictos)
        if ocupadas + cantidad <= art["existencia_total"] + EPS:
            return []
    tipo = "óptico" if art["subtipo"] == "optico" else "de medición"
    return [
        f"Traslape de horario: el equipo {tipo} «{art['nombre']}» ya está ocupado el {fecha} "
        f"de {c['hora_inicio']} a {c['hora_fin']} ({c['origen']}, {c['usuario']})."
        for c in conflictos
    ]


# ---------------------------------------------------------------------------
# Usuarios: adeudos y validaciones de elegibilidad
# ---------------------------------------------------------------------------
def obtener_usuario(db, usuario_id):
    fila = db.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    if fila is None:
        raise ErrorNoEncontrado(f"No existe el usuario con id {usuario_id}.")
    return fila


def adeudos_activos(db, usuario_id):
    return db.execute(
        """SELECT ad.*, a.nombre AS articulo, a.unidad
             FROM adeudos ad JOIN articulos a ON a.id = ad.articulo_id
            WHERE ad.usuario_id = ? AND ad.estado = 'activo'
            ORDER BY ad.id""",
        (usuario_id,),
    ).fetchall()


def validar_usuario_habilitado(db, usuario):
    """Reglas 5 y 6: usuario activo, externos completos y sin adeudos."""
    if not usuario["activo"]:
        raise ErrorRegla(f"El usuario «{usuario['nombre']}» está dado de baja.")
    if usuario["tipo"] == "externo" and not (usuario["responsable_academico"] and usuario["institucion_procedencia"]):
        raise ErrorRegla("Las terceras personas requieren responsable académico e institución de procedencia.")
    adeudos = adeudos_activos(db, usuario["id"])
    if adeudos:
        raise ErrorRegla(
            f"Préstamo bloqueado: «{usuario['nombre']}» tiene {len(adeudos)} adeudo(s) activo(s). "
            "Debe liquidarlos antes de recibir nuevos préstamos.",
            detalles=[f"Adeudo #{a['id']}: {fmt(a['cantidad'])} {a['unidad']} de «{a['articulo']}» "
                      f"({a['motivo']}) – préstamo #{a['prestamo_id']}" for a in adeudos],
        )


def leer_datos_usuario(data):
    tipo = leer_texto(data, "tipo", "Tipo de usuario")
    if tipo not in TIPOS_USUARIO:
        raise ErrorValidacion("Tipo de usuario inválido (estudiante, docente o externo).")
    datos = {
        "tipo": tipo,
        "nombre": leer_texto(data, "nombre", "Nombre", max_len=120),
        "identificador": leer_texto(data, "identificador", "Matrícula / no. de empleado / identificación", max_len=40),
        "correo": leer_texto(data, "correo", "Correo", requerido=False, max_len=120),
        "telefono": leer_texto(data, "telefono", "Teléfono", requerido=False, max_len=30),
        "carrera_o_departamento": leer_texto(data, "carrera_o_departamento", "Carrera o departamento", requerido=False, max_len=120),
        "responsable_academico": leer_texto(data, "responsable_academico", "Responsable académico", requerido=False, max_len=120),
        "institucion_procedencia": leer_texto(data, "institucion_procedencia", "Institución de procedencia", requerido=False, max_len=160),
        "activo": 1 if es_verdadero(data.get("activo")) else 0,
    }
    if datos["correo"] and not CORREO_RE.match(datos["correo"]):
        raise ErrorValidacion("El correo electrónico no tiene un formato válido.")
    if tipo == "externo":
        faltan = []
        if not datos["responsable_academico"]:
            faltan.append("responsable académico")
        if not datos["institucion_procedencia"]:
            faltan.append("institución de procedencia")
        if faltan:
            raise ErrorValidacion("Para terceras personas (externos) es obligatorio indicar: " + " e ".join(faltan) + ".")
    else:
        datos["responsable_academico"] = None
        datos["institucion_procedencia"] = None
    return datos


# ---------------------------------------------------------------------------
# Préstamos: serialización
# ---------------------------------------------------------------------------
def prestamo_a_dict(db, prestamo_id):
    p = db.execute(
        """SELECT p.*, u.nombre AS usuario, u.tipo AS tipo_usuario, u.identificador
             FROM prestamos p JOIN usuarios u ON u.id = p.usuario_id
            WHERE p.id = ?""",
        (prestamo_id,),
    ).fetchone()
    if p is None:
        raise ErrorNoEncontrado(f"No existe el préstamo #{prestamo_id}.")
    d = dict(p)
    renglones = db.execute(
        """SELECT dp.*, a.clave, a.nombre AS articulo, a.unidad, a.categoria, a.subtipo
             FROM detalle_prestamo dp JOIN articulos a ON a.id = dp.articulo_id
            WHERE dp.prestamo_id = ? ORDER BY dp.id""",
        (prestamo_id,),
    ).fetchall()
    d["detalle"] = []
    for r in renglones:
        rd = dict(r)
        rd["pendiente"] = round(r["cantidad"] - r["cant_bueno"] - r["cant_danado"]
                                - r["cant_faltante"] - r["cant_consumida"], 3)
        d["detalle"].append(rd)
    d["vencido"] = d["estado"] == "activo" and hoy().isoformat() > d["fecha_limite"]
    return d


# ===========================================================================
# RUTAS
# ===========================================================================
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/resumen")
def resumen():
    db = get_db()
    minimo_default = parametro("existencia_minima_default")
    articulos = [articulo_a_dict(f, minimo_default) for f in db.execute("SELECT * FROM articulos WHERE activo = 1")]
    uno = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    return jsonify(
        ok=True,
        articulos=len(articulos),
        alertas=sum(1 for a in articulos if a["alerta_minimo"]),
        prestamos_activos=uno("SELECT COUNT(*) FROM prestamos WHERE estado = 'activo'"),
        prestamos_vencidos=uno("SELECT COUNT(*) FROM prestamos WHERE estado = 'activo' AND fecha_limite < ?", hoy().isoformat()),
        adeudos_activos=uno("SELECT COUNT(*) FROM adeudos WHERE estado = 'activo'"),
        solicitudes_pendientes=uno("SELECT COUNT(*) FROM solicitudes_practica WHERE estado = 'pendiente'"),
    )


# ---------------------------------------------------------------------------
# M1 · Inventario unificado
# ---------------------------------------------------------------------------
def leer_datos_articulo(data):
    categoria = leer_texto(data, "categoria", "Categoría")
    if categoria not in CATEGORIAS:
        raise ErrorValidacion("Categoría inválida (reactivo, cristaleria, equipo_biologia, equipo_fisica).")
    subtipo = leer_texto(data, "subtipo", "Subtipo", requerido=False) or "general"
    if subtipo not in SUBTIPOS:
        raise ErrorValidacion("Subtipo inválido (general, medicion, optico).")
    if subtipo != "general" and not categoria.startswith("equipo"):
        raise ErrorValidacion("Solo los equipos pueden clasificarse como de medición u ópticos.")
    return {
        "clave": leer_texto(data, "clave", "Clave", max_len=30).upper(),
        "nombre": leer_texto(data, "nombre", "Nombre", max_len=150),
        "categoria": categoria,
        "subtipo": subtipo,
        "unidad": leer_texto(data, "unidad", "Unidad", requerido=False, max_len=20) or "pieza",
        # Reactivos admiten decimales (g, mL); lo demás se cuenta por piezas.
        "existencia_total": leer_numero(data.get("existencia_total"), "Existencia total",
                                        entero=(categoria != "reactivo"), minimo=0),
        "existencia_minima": leer_numero(data.get("existencia_minima"), "Existencia mínima",
                                         minimo=0, permitir_vacio=True),
        "ubicacion": leer_texto(data, "ubicacion", "Ubicación", max_len=120),
        "descripcion": leer_texto(data, "descripcion", "Descripción", requerido=False, max_len=500),
        "activo": 1 if es_verdadero(data.get("activo")) else 0,
    }


@app.get("/api/articulos")
def listar_articulos():
    db = get_db()
    sql, params = "SELECT * FROM articulos WHERE 1 = 1", []
    if request.args.get("incluir_inactivos") != "1":
        sql += " AND activo = 1"
    if request.args.get("categoria"):
        sql += " AND categoria = ?"
        params.append(request.args["categoria"])
    if request.args.get("q"):
        sql += " AND (nombre LIKE ? OR clave LIKE ? OR ubicacion LIKE ?)"
        params += [f"%{request.args['q']}%"] * 3
    sql += " ORDER BY categoria, clave"
    minimo_default = parametro("existencia_minima_default")
    articulos = [articulo_a_dict(f, minimo_default) for f in db.execute(sql, params)]
    if request.args.get("alerta") == "1":
        articulos = [a for a in articulos if a["alerta_minimo"]]
    return jsonify(ok=True, articulos=articulos)


@app.get("/api/articulos/<int:articulo_id>")
def ver_articulo(articulo_id):
    db = get_db()
    return jsonify(ok=True, articulo=articulo_a_dict(obtener_articulo(db, articulo_id),
                                                     parametro("existencia_minima_default")))


@app.post("/api/articulos")
def crear_articulo():
    datos = leer_datos_articulo(cuerpo_json())
    with transaccion() as db:
        if db.execute("SELECT 1 FROM articulos WHERE clave = ?", (datos["clave"],)).fetchone():
            raise ErrorRegla(f"Ya existe un artículo con la clave {datos['clave']}.")
        cur = db.execute(
            """INSERT INTO articulos (clave, nombre, categoria, subtipo, unidad, existencia_total,
                                      existencia_disponible, existencia_minima, ubicacion, descripcion, activo)
               VALUES (:clave, :nombre, :categoria, :subtipo, :unidad, :existencia_total,
                       :existencia_total, :existencia_minima, :ubicacion, :descripcion, :activo)""",
            datos,
        )
        nuevo_id = cur.lastrowid
        alertas = alertas_existencia(db, [nuevo_id])
    db = get_db()
    return jsonify(ok=True, mensaje="Artículo registrado.",
                   articulo=articulo_a_dict(obtener_articulo(db, nuevo_id), parametro("existencia_minima_default")),
                   alertas=alertas), 201


@app.put("/api/articulos/<int:articulo_id>")
def editar_articulo(articulo_id):
    datos = leer_datos_articulo(cuerpo_json())
    with transaccion() as db:
        actual = obtener_articulo(db, articulo_id)
        if db.execute("SELECT 1 FROM articulos WHERE clave = ? AND id <> ?", (datos["clave"], articulo_id)).fetchone():
            raise ErrorRegla(f"Ya existe otro artículo con la clave {datos['clave']}.")
        en_uso = round(actual["existencia_total"] - actual["existencia_disponible"], 3)
        if en_uso > 0 and datos["categoria"] != actual["categoria"]:
            raise ErrorRegla("No se puede cambiar la categoría de un artículo que tiene unidades prestadas.")
        # Ajuste de inventario: lo prestado no cambia; la diferencia se refleja en lo disponible.
        nueva_disponible = round(datos["existencia_total"] - en_uso, 3)
        if nueva_disponible < -EPS:
            raise ErrorRegla(
                f"La existencia total no puede ser menor que las unidades prestadas actualmente ({fmt(en_uso)})."
            )
        datos.update(id=articulo_id, existencia_disponible=max(nueva_disponible, 0), actualizado_en=ahora())
        db.execute(
            """UPDATE articulos SET clave = :clave, nombre = :nombre, categoria = :categoria, subtipo = :subtipo,
                      unidad = :unidad, existencia_total = :existencia_total,
                      existencia_disponible = :existencia_disponible, existencia_minima = :existencia_minima,
                      ubicacion = :ubicacion, descripcion = :descripcion, activo = :activo,
                      actualizado_en = :actualizado_en
                WHERE id = :id""",
            datos,
        )
        alertas = alertas_existencia(db, [articulo_id])
    db = get_db()
    return jsonify(ok=True, mensaje="Artículo actualizado.",
                   articulo=articulo_a_dict(obtener_articulo(db, articulo_id), parametro("existencia_minima_default")),
                   alertas=alertas)


@app.get("/api/alertas")
def listar_alertas():
    db = get_db()
    ids = [f["id"] for f in db.execute("SELECT id FROM articulos WHERE activo = 1")]
    return jsonify(ok=True, alertas=alertas_existencia(db, ids))


# ---------------------------------------------------------------------------
# M2 · Prestatarios
# ---------------------------------------------------------------------------
@app.get("/api/usuarios")
def listar_usuarios():
    db = get_db()
    sql = """SELECT u.*, (SELECT COUNT(*) FROM adeudos ad WHERE ad.usuario_id = u.id AND ad.estado = 'activo') AS adeudos_activos,
                    (SELECT COUNT(*) FROM prestamos p WHERE p.usuario_id = u.id AND p.estado = 'activo') AS prestamos_activos
               FROM usuarios u WHERE 1 = 1"""
    params = []
    if request.args.get("tipo"):
        sql += " AND u.tipo = ?"
        params.append(request.args["tipo"])
    if request.args.get("q"):
        sql += " AND (u.nombre LIKE ? OR u.identificador LIKE ?)"
        params += [f"%{request.args['q']}%"] * 2
    sql += " ORDER BY u.tipo, u.nombre"
    return jsonify(ok=True, usuarios=[dict(f) for f in db.execute(sql, params)])


@app.post("/api/usuarios")
def crear_usuario():
    datos = leer_datos_usuario(cuerpo_json())
    with transaccion() as db:
        if db.execute("SELECT 1 FROM usuarios WHERE identificador = ?", (datos["identificador"],)).fetchone():
            raise ErrorRegla(f"Ya existe un usuario con el identificador {datos['identificador']}.")
        cur = db.execute(
            """INSERT INTO usuarios (tipo, nombre, identificador, correo, telefono, carrera_o_departamento,
                                     responsable_academico, institucion_procedencia, activo)
               VALUES (:tipo, :nombre, :identificador, :correo, :telefono, :carrera_o_departamento,
                       :responsable_academico, :institucion_procedencia, :activo)""",
            datos,
        )
        nuevo_id = cur.lastrowid
    return jsonify(ok=True, mensaje="Prestatario registrado.", usuario=dict(obtener_usuario(get_db(), nuevo_id))), 201


@app.put("/api/usuarios/<int:usuario_id>")
def editar_usuario(usuario_id):
    datos = leer_datos_usuario(cuerpo_json())
    with transaccion() as db:
        obtener_usuario(db, usuario_id)
        if db.execute("SELECT 1 FROM usuarios WHERE identificador = ? AND id <> ?",
                      (datos["identificador"], usuario_id)).fetchone():
            raise ErrorRegla(f"Ya existe otro usuario con el identificador {datos['identificador']}.")
        datos["id"] = usuario_id
        db.execute(
            """UPDATE usuarios SET tipo = :tipo, nombre = :nombre, identificador = :identificador, correo = :correo,
                      telefono = :telefono, carrera_o_departamento = :carrera_o_departamento,
                      responsable_academico = :responsable_academico,
                      institucion_procedencia = :institucion_procedencia, activo = :activo
                WHERE id = :id""",
            datos,
        )
    return jsonify(ok=True, mensaje="Prestatario actualizado.", usuario=dict(obtener_usuario(get_db(), usuario_id)))


@app.get("/api/usuarios/<int:usuario_id>/estado")
def estado_usuario(usuario_id):
    """Verificación de estado en ventanilla: ¿puede recibir un préstamo?"""
    db = get_db()
    u = obtener_usuario(db, usuario_id)
    adeudos = [dict(a) for a in adeudos_activos(db, usuario_id)]
    prestamos = [prestamo_a_dict(db, f["id"]) for f in
                 db.execute("SELECT id FROM prestamos WHERE usuario_id = ? AND estado = 'activo' ORDER BY id", (usuario_id,))]
    motivos, avisos = [], []
    if not u["activo"]:
        motivos.append("El usuario está dado de baja.")
    if u["tipo"] == "externo" and not (u["responsable_academico"] and u["institucion_procedencia"]):
        motivos.append("Faltan responsable académico o institución de procedencia.")
    if adeudos:
        motivos.append(f"Tiene {len(adeudos)} adeudo(s) activo(s).")
    maximo = parametro("max_prestamos_activos")
    directos = sum(1 for p in prestamos if not p["solicitud_id"])
    if directos >= maximo:
        motivos.append(f"Alcanzó el máximo de {maximo} préstamo(s) directo(s) simultáneo(s).")
    vencidos = [p for p in prestamos if p["vencido"]]
    if vencidos:
        avisos.append(f"Tiene {len(vencidos)} préstamo(s) con fecha límite vencida.")
    return jsonify(ok=True, usuario=dict(u), puede_recibir_prestamo=not motivos,
                   motivos=motivos, avisos=avisos, adeudos=adeudos, prestamos_activos=prestamos)


# ---------------------------------------------------------------------------
# M3 · Solicitudes de práctica docente
# ---------------------------------------------------------------------------
def solicitud_a_dict(db, fila):
    d = dict(fila)
    d["articulos"] = [dict(r) for r in db.execute(
        """SELECT ds.articulo_id, ds.cantidad, a.clave, a.nombre, a.unidad, a.subtipo
             FROM detalle_solicitud ds JOIN articulos a ON a.id = ds.articulo_id
            WHERE ds.solicitud_id = ? ORDER BY ds.id""", (fila["id"],))]
    return d


@app.get("/api/solicitudes")
def listar_solicitudes():
    db = get_db()
    sql = """SELECT s.*, u.nombre AS docente FROM solicitudes_practica s
               JOIN usuarios u ON u.id = s.docente_id WHERE 1 = 1"""
    params = []
    for campo, columna in (("docente_id", "s.docente_id"), ("estado", "s.estado"), ("fecha", "s.fecha_practica")):
        if request.args.get(campo):
            sql += f" AND {columna} = ?"
            params.append(request.args[campo])
    sql += " ORDER BY s.fecha_practica DESC, s.hora_inicio"
    return jsonify(ok=True, solicitudes=[solicitud_a_dict(db, f) for f in db.execute(sql, params).fetchall()])


@app.post("/api/solicitudes")
def crear_solicitud():
    data = cuerpo_json()
    docente_id = leer_numero(data.get("docente_id"), "Docente", entero=True, minimo=1)
    nombre_practica = leer_texto(data, "nombre_practica", "Nombre de la práctica", max_len=150)
    asignatura = leer_texto(data, "asignatura", "Asignatura", max_len=120)
    grupo = leer_texto(data, "grupo", "Grupo", requerido=False, max_len=20)
    num_alumnos = leer_numero(data.get("num_alumnos"), "Número de alumnos", entero=True, minimo=1)
    laboratorio = leer_texto(data, "laboratorio", "Laboratorio", requerido=False, max_len=80)
    observaciones = leer_texto(data, "observaciones", "Observaciones", requerido=False, max_len=500)
    fecha = leer_fecha(data.get("fecha_practica"), "Fecha de la práctica")
    hora_inicio = leer_hora(data.get("hora_inicio"), "Hora de inicio")
    hora_fin = leer_hora(data.get("hora_fin"), "Hora de término")

    with transaccion() as db:
        docente = obtener_usuario(db, docente_id)
        if docente["tipo"] != "docente":
            raise ErrorRegla("Solo los docentes pueden registrar solicitudes de práctica.")
        validar_usuario_habilitado(db, docente)

        anticipacion = parametro("dias_anticipacion_practica")
        fecha_minima = hoy() + timedelta(days=anticipacion)
        if fecha < fecha_minima:
            raise ErrorRegla(f"Las prácticas se solicitan con al menos {anticipacion} día(s) de anticipación "
                             f"(fecha mínima: {fecha_minima.isoformat()}).")
        validar_horario_servicio(hora_inicio, hora_fin)

        items = normalizar_items(db, data.get("articulos"))
        errores = []
        for art, cantidad in items:
            errores += errores_disponibilidad(art, cantidad)
            errores += errores_traslape(db, art, cantidad, fecha.isoformat(), hora_inicio, hora_fin)
        if errores:
            raise ErrorRegla("Solicitud rechazada por las validaciones de inventario y horario.", detalles=errores)

        cur = db.execute(
            """INSERT INTO solicitudes_practica (docente_id, nombre_practica, asignatura, grupo, num_alumnos,
                                                 laboratorio, fecha_practica, hora_inicio, hora_fin, observaciones)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (docente_id, nombre_practica, asignatura, grupo, num_alumnos, laboratorio,
             fecha.isoformat(), hora_inicio, hora_fin, observaciones),
        )
        sid = cur.lastrowid
        db.executemany("INSERT INTO detalle_solicitud (solicitud_id, articulo_id, cantidad) VALUES (?, ?, ?)",
                       [(sid, art["id"], cantidad) for art, cantidad in items])
        fila = db.execute("SELECT s.*, u.nombre AS docente FROM solicitudes_practica s "
                          "JOIN usuarios u ON u.id = s.docente_id WHERE s.id = ?", (sid,)).fetchone()
        solicitud = solicitud_a_dict(db, fila)
    return jsonify(ok=True, mensaje=f"Solicitud #{sid} registrada; queda pendiente de aprobación.",
                   solicitud=solicitud), 201


TRANSICIONES_SOLICITUD = {
    "pendiente": {"aprobada", "rechazada", "cancelada"},
    "aprobada": {"cancelada"},
}


@app.patch("/api/solicitudes/<int:solicitud_id>/estado")
def cambiar_estado_solicitud(solicitud_id):
    data = cuerpo_json()
    nuevo = leer_texto(data, "estado", "Estado")
    motivo = leer_texto(data, "motivo", "Motivo", requerido=False, max_len=300)
    with transaccion() as db:
        s = db.execute("SELECT * FROM solicitudes_practica WHERE id = ?", (solicitud_id,)).fetchone()
        if s is None:
            raise ErrorNoEncontrado(f"No existe la solicitud #{solicitud_id}.")
        if nuevo not in TRANSICIONES_SOLICITUD.get(s["estado"], set()):
            raise ErrorRegla(f"No se puede pasar una solicitud de '{s['estado']}' a '{nuevo}'.")
        if nuevo == "rechazada" and not motivo:
            raise ErrorValidacion("Indique el motivo del rechazo.")
        db.execute("UPDATE solicitudes_practica SET estado = ?, motivo_rechazo = COALESCE(?, motivo_rechazo) WHERE id = ?",
                   (nuevo, motivo, solicitud_id))
    return jsonify(ok=True, mensaje=f"Solicitud #{solicitud_id} marcada como {nuevo}.")


# ---------------------------------------------------------------------------
# M4 · Entregas (préstamos)
# ---------------------------------------------------------------------------
@app.get("/api/prestamos")
def listar_prestamos():
    db = get_db()
    sql, params = "SELECT id FROM prestamos WHERE 1 = 1", []
    if request.args.get("estado"):
        sql += " AND estado = ?"
        params.append(request.args["estado"])
    if request.args.get("usuario_id"):
        sql += " AND usuario_id = ?"
        params.append(request.args["usuario_id"])
    sql += " ORDER BY id DESC LIMIT 300"
    return jsonify(ok=True, prestamos=[prestamo_a_dict(db, f["id"]) for f in db.execute(sql, params).fetchall()])


@app.get("/api/prestamos/<int:prestamo_id>")
def ver_prestamo(prestamo_id):
    return jsonify(ok=True, prestamo=prestamo_a_dict(get_db(), prestamo_id))


@app.post("/api/prestamos")
def crear_prestamo():
    """Ventanilla de entrega.

    Dos modalidades:
      * {"solicitud_id": N, ...}  -> atiende una solicitud de práctica aprobada.
      * {"usuario_id": N, "articulos": [...], "fecha_uso", "hora_inicio", "hora_fin"} -> préstamo directo.
    """
    data = cuerpo_json()
    entregado_por = leer_texto(data, "entregado_por", "Entregado por", requerido=False, max_len=80)
    observaciones = leer_texto(data, "observaciones", "Observaciones", requerido=False, max_len=500)

    with transaccion() as db:
        solicitud = None
        if data.get("solicitud_id") not in (None, ""):
            sid = leer_numero(data.get("solicitud_id"), "Solicitud", entero=True, minimo=1)
            solicitud = db.execute("SELECT * FROM solicitudes_practica WHERE id = ?", (sid,)).fetchone()
            if solicitud is None:
                raise ErrorNoEncontrado(f"No existe la solicitud #{sid}.")
            if solicitud["estado"] != "aprobada":
                raise ErrorRegla(f"La solicitud #{sid} está '{solicitud['estado']}'; solo se entregan solicitudes aprobadas.")
            usuario_id = solicitud["docente_id"]
            fecha_uso = date.fromisoformat(solicitud["fecha_practica"])
            hora_inicio, hora_fin = solicitud["hora_inicio"], solicitud["hora_fin"]
            items_crudos = [{"articulo_id": r["articulo_id"], "cantidad": r["cantidad"]} for r in
                            db.execute("SELECT articulo_id, cantidad FROM detalle_solicitud WHERE solicitud_id = ?", (sid,))]
        else:
            usuario_id = leer_numero(data.get("usuario_id"), "Prestatario", entero=True, minimo=1)
            fecha_uso = leer_fecha(data["fecha_uso"], "Fecha de uso") if data.get("fecha_uso") else hoy()
            hora_inicio = leer_hora(data["hora_inicio"], "Hora de inicio") if data.get("hora_inicio") else None
            hora_fin = leer_hora(data["hora_fin"], "Hora de término") if data.get("hora_fin") else None
            items_crudos = data.get("articulos")

        # --- Reglas 5 y 6: usuario habilitado (sin adeudos, externo completo) ---
        usuario = obtener_usuario(db, usuario_id)
        validar_usuario_habilitado(db, usuario)

        if solicitud is None:
            if fecha_uso < hoy():
                raise ErrorValidacion("La fecha de uso no puede ser anterior a hoy.")
            maximo = parametro("max_prestamos_activos")
            activos = db.execute("SELECT COUNT(*) FROM prestamos WHERE usuario_id = ? AND estado = 'activo' "
                                 "AND solicitud_id IS NULL", (usuario_id,)).fetchone()[0]
            if activos >= maximo:
                raise ErrorRegla(f"«{usuario['nombre']}» ya tiene {activos} préstamo(s) directo(s) activo(s) "
                                 f"(máximo permitido: {maximo}).")

        items = normalizar_items(db, items_crudos)

        # --- Regla 2: los equipos con control de horario exigen rango de horas ---
        if (hora_inicio is None) != (hora_fin is None):
            raise ErrorValidacion("Indique tanto la hora de inicio como la de término.")
        con_horario = [art["nombre"] for art, _ in items if art["subtipo"] in SUBTIPOS_CON_HORARIO]
        if con_horario and hora_inicio is None:
            raise ErrorValidacion("Los equipos de medición u ópticos requieren fecha y rango de horas de uso.",
                                  detalles=con_horario)
        if hora_inicio:
            validar_horario_servicio(hora_inicio, hora_fin)

        # --- Reglas 1, 2 y 3: disponibilidad y traslapes (se reportan todos los problemas) ---
        errores = []
        for art, cantidad in items:
            errores += errores_disponibilidad(art, cantidad)
            if hora_inicio:
                errores += errores_traslape(db, art, cantidad, fecha_uso.isoformat(), hora_inicio, hora_fin,
                                            excluir_solicitud=solicitud["id"] if solicitud else None)
        if errores:
            raise ErrorRegla("Préstamo rechazado.", detalles=errores)

        # --- Registro del préstamo ---
        plazo = parametro(f"plazo_dias_{usuario['tipo']}")
        fecha_limite = (fecha_uso + timedelta(days=plazo)).isoformat()
        cur = db.execute(
            """INSERT INTO prestamos (usuario_id, solicitud_id, fecha_entrega, fecha_uso, hora_inicio, hora_fin,
                                      fecha_limite, estado, entregado_por, observaciones)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'activo', ?, ?)""",
            (usuario_id, solicitud["id"] if solicitud else None, ahora(), fecha_uso.isoformat(),
             hora_inicio, hora_fin, fecha_limite, entregado_por, observaciones),
        )
        prestamo_id = cur.lastrowid

        hay_pendientes = False
        for art, cantidad in items:
            es_reactivo = art["categoria"] == "reactivo"
            hay_pendientes = hay_pendientes or not es_reactivo
            # Los reactivos son consumibles: salen del disponible y del total.
            db.execute(
                """INSERT INTO detalle_prestamo (prestamo_id, articulo_id, cantidad, cant_consumida, condicion)
                   VALUES (?, ?, ?, ?, ?)""",
                (prestamo_id, art["id"], cantidad, cantidad if es_reactivo else 0,
                 "Consumido" if es_reactivo else "Pendiente"),
            )
            # UPDATE condicionado: si otra operación ya tomó la existencia, no se actualiza
            # ninguna fila y se aborta todo (nunca queda una existencia negativa).
            cur = db.execute(
                """UPDATE articulos
                      SET existencia_disponible = round(existencia_disponible - :c, 3),
                          existencia_total      = round(existencia_total - :ct, 3),
                          actualizado_en        = :ahora
                    WHERE id = :id AND existencia_disponible >= :c - 1e-9""",
                {"c": cantidad, "ct": cantidad if es_reactivo else 0, "ahora": ahora(), "id": art["id"]},
            )
            if cur.rowcount != 1:
                raise ErrorRegla(f"La existencia de «{art['nombre']}» cambió durante la operación; intente de nuevo.")

        if not hay_pendientes:   # solo reactivos: la dispensación queda cerrada de inmediato
            db.execute("UPDATE prestamos SET estado = 'devuelto', fecha_cierre = ? WHERE id = ?", (ahora(), prestamo_id))
        if solicitud:
            db.execute("UPDATE solicitudes_practica SET estado = 'atendida' WHERE id = ?", (solicitud["id"],))

        alertas = alertas_existencia(db, [art["id"] for art, _ in items])
        prestamo = prestamo_a_dict(db, prestamo_id)

    return jsonify(ok=True, mensaje=f"Préstamo #{prestamo_id} registrado. Fecha límite de devolución: {fecha_limite}.",
                   prestamo=prestamo, alertas=alertas), 201


# ---------------------------------------------------------------------------
# M4 · Devoluciones
# ---------------------------------------------------------------------------
@app.post("/api/prestamos/<int:prestamo_id>/devolucion")
def registrar_devolucion(prestamo_id):
    """Recepción de devolución (total o parcial).

    Cuerpo: {"renglones": [{"detalle_id", "bueno", "danado", "faltante", "observaciones"}],
             "recibido_por", "observaciones"}

    * Bueno    -> la unidad regresa a la existencia disponible.
    * Dañado / Faltante -> se genera un adeudo por persona y artículo; la unidad
      NO vuelve al disponible (ya se había descontado al entregarla) y además se
      descuenta de la existencia total, porque deja de estar en servicio.
    """
    data = cuerpo_json()
    renglones = data.get("renglones")
    recibido_por = leer_texto(data, "recibido_por", "Recibido por", requerido=False, max_len=80)
    observaciones = leer_texto(data, "observaciones", "Observaciones", requerido=False, max_len=500)
    if not isinstance(renglones, list) or not renglones:
        raise ErrorValidacion("Indique al menos un renglón a devolver.")

    with transaccion() as db:
        p = db.execute("SELECT * FROM prestamos WHERE id = ?", (prestamo_id,)).fetchone()
        if p is None:
            raise ErrorNoEncontrado(f"No existe el préstamo #{prestamo_id}.")
        if p["estado"] != "activo":
            raise ErrorRegla(f"El préstamo #{prestamo_id} ya está cerrado ({p['estado']}).")
        detalles = {d["id"]: d for d in db.execute(
            """SELECT dp.*, a.nombre AS articulo, a.unidad FROM detalle_prestamo dp
                 JOIN articulos a ON a.id = dp.articulo_id WHERE dp.prestamo_id = ?""", (prestamo_id,))}

        adeudos_generados, afectados, vistos, total_recibido = [], [], set(), 0
        for i, r in enumerate(renglones, start=1):
            if not isinstance(r, dict):
                raise ErrorValidacion(f"Renglón {i}: formato inválido.")
            did = leer_numero(r.get("detalle_id"), f"Renglón {i}: detalle", entero=True, minimo=1)
            if did not in detalles:
                raise ErrorValidacion(f"Renglón {i}: el detalle #{did} no pertenece al préstamo #{prestamo_id}.")
            if did in vistos:
                raise ErrorValidacion(f"Renglón {i}: el detalle #{did} está repetido.")
            vistos.add(did)
            d = detalles[did]
            bueno = leer_numero(r.get("bueno") or 0, f"«{d['articulo']}» en buen estado", entero=True, minimo=0)
            danado = leer_numero(r.get("danado") or 0, f"«{d['articulo']}» dañado", entero=True, minimo=0)
            faltante = leer_numero(r.get("faltante") or 0, f"«{d['articulo']}» faltante", entero=True, minimo=0)
            recibido = bueno + danado + faltante
            if recibido == 0:
                continue
            pendiente = round(d["cantidad"] - d["cant_bueno"] - d["cant_danado"] - d["cant_faltante"] - d["cant_consumida"], 3)
            if recibido > pendiente + EPS:
                raise ErrorRegla(f"«{d['articulo']}»: se reportan {fmt(recibido)} unidades pero solo hay "
                                 f"{fmt(pendiente)} pendiente(s) de devolución.")
            total_recibido += recibido

            nb, nd, nf = d["cant_bueno"] + bueno, d["cant_danado"] + danado, d["cant_faltante"] + faltante
            completo = abs(nb + nd + nf + d["cant_consumida"] - d["cantidad"]) < EPS
            if not completo:
                condicion = "Pendiente"
            else:
                presentes = [c for c, n in (("Bueno", nb), ("Dañado", nd), ("Faltante", nf)) if n > 0]
                condicion = presentes[0] if len(presentes) == 1 else "Mixta"
            obs = leer_texto(r, "observaciones", "Observaciones del renglón", requerido=False, max_len=300)
            db.execute(
                """UPDATE detalle_prestamo SET cant_bueno = ?, cant_danado = ?, cant_faltante = ?, condicion = ?,
                          fecha_devolucion = ?, observaciones = COALESCE(?, observaciones) WHERE id = ?""",
                (nb, nd, nf, condicion, ahora(), obs, did),
            )
            # Existencias: lo bueno regresa al anaquel; lo dañado/faltante sale del total.
            db.execute(
                """UPDATE articulos SET existencia_disponible = round(existencia_disponible + ?, 3),
                          existencia_total = round(existencia_total - ?, 3), actualizado_en = ?
                    WHERE id = ?""",
                (bueno, danado + faltante, ahora(), d["articulo_id"]),
            )
            afectados.append(d["articulo_id"])

            # Regla 4: adeudo automático vinculado a la persona.
            for motivo, cantidad in (("Dañado", danado), ("Faltante", faltante)):
                if cantidad > 0:
                    cur = db.execute(
                        """INSERT INTO adeudos (usuario_id, prestamo_id, detalle_id, articulo_id, cantidad, motivo, descripcion)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (p["usuario_id"], prestamo_id, did, d["articulo_id"], cantidad, motivo,
                         obs or f"{motivo}: {fmt(cantidad)} {d['unidad']} de «{d['articulo']}»"),
                    )
                    adeudos_generados.append({"id": cur.lastrowid, "articulo": d["articulo"],
                                              "cantidad": cantidad, "motivo": motivo})

        if total_recibido == 0:
            raise ErrorValidacion("No se registró ninguna unidad devuelta.")

        # ¿Se cerró el préstamo?
        pendientes = db.execute(
            """SELECT COUNT(*) FROM detalle_prestamo
                WHERE prestamo_id = ? AND (cantidad - cant_bueno - cant_danado - cant_faltante - cant_consumida) > 1e-9""",
            (prestamo_id,)).fetchone()[0]
        if pendientes == 0:
            incidencias = db.execute("SELECT COUNT(*) FROM detalle_prestamo WHERE prestamo_id = ? "
                                     "AND (cant_danado > 0 OR cant_faltante > 0)", (prestamo_id,)).fetchone()[0]
            db.execute("UPDATE prestamos SET estado = ?, fecha_cierre = ? WHERE id = ?",
                       ("devuelto_con_incidencias" if incidencias else "devuelto", ahora(), prestamo_id))
        db.execute("UPDATE prestamos SET recibido_por = COALESCE(?, recibido_por), "
                   "observaciones = COALESCE(?, observaciones) WHERE id = ?",
                   (recibido_por, observaciones, prestamo_id))

        alertas = alertas_existencia(db, afectados)
        prestamo = prestamo_a_dict(db, prestamo_id)

    mensaje = f"Devolución registrada en el préstamo #{prestamo_id}."
    if adeudos_generados:
        mensaje += f" Se generaron {len(adeudos_generados)} adeudo(s); el usuario queda bloqueado hasta liquidarlos."
    return jsonify(ok=True, mensaje=mensaje, prestamo=prestamo, adeudos_generados=adeudos_generados, alertas=alertas)


# ---------------------------------------------------------------------------
# Adeudos
# ---------------------------------------------------------------------------
@app.get("/api/adeudos")
def listar_adeudos():
    db = get_db()
    sql = """SELECT ad.*, u.nombre AS usuario, u.identificador, a.nombre AS articulo, a.unidad
               FROM adeudos ad JOIN usuarios u ON u.id = ad.usuario_id JOIN articulos a ON a.id = ad.articulo_id
              WHERE 1 = 1"""
    params = []
    if request.args.get("estado"):
        sql += " AND ad.estado = ?"
        params.append(request.args["estado"])
    if request.args.get("usuario_id"):
        sql += " AND ad.usuario_id = ?"
        params.append(request.args["usuario_id"])
    sql += " ORDER BY ad.estado, ad.id DESC"
    return jsonify(ok=True, adeudos=[dict(f) for f in db.execute(sql, params)])


@app.post("/api/adeudos/<int:adeudo_id>/liquidar")
def liquidar_adeudo(adeudo_id):
    """Liquida un adeudo. Con 'reposicion' la pieza repuesta vuelve al inventario."""
    data = cuerpo_json()
    forma = leer_texto(data, "forma", "Forma de liquidación")
    if forma not in FORMAS_LIQUIDACION:
        raise ErrorValidacion("Forma de liquidación inválida (reposicion, pago o condonacion).")
    notas = leer_texto(data, "notas", "Notas", requerido=False, max_len=300)
    with transaccion() as db:
        ad = db.execute("SELECT * FROM adeudos WHERE id = ?", (adeudo_id,)).fetchone()
        if ad is None:
            raise ErrorNoEncontrado(f"No existe el adeudo #{adeudo_id}.")
        if ad["estado"] != "activo":
            raise ErrorRegla(f"El adeudo #{adeudo_id} ya fue liquidado.")
        db.execute("""UPDATE adeudos SET estado = 'liquidado', liquidado_en = ?, forma_liquidacion = ?,
                             notas_liquidacion = ? WHERE id = ?""", (ahora(), forma, notas, adeudo_id))
        if forma == "reposicion":
            db.execute("""UPDATE articulos SET existencia_total = round(existencia_total + ?, 3),
                                 existencia_disponible = round(existencia_disponible + ?, 3), actualizado_en = ?
                           WHERE id = ?""", (ad["cantidad"], ad["cantidad"], ahora(), ad["articulo_id"]))
        restantes = db.execute("SELECT COUNT(*) FROM adeudos WHERE usuario_id = ? AND estado = 'activo'",
                               (ad["usuario_id"],)).fetchone()[0]
    mensaje = f"Adeudo #{adeudo_id} liquidado ({forma})."
    mensaje += " El usuario ya puede recibir préstamos." if restantes == 0 else f" Aún tiene {restantes} adeudo(s) activo(s)."
    return jsonify(ok=True, mensaje=mensaje, adeudos_restantes=restantes)


# ---------------------------------------------------------------------------
# Parámetros del sistema
# ---------------------------------------------------------------------------
@app.get("/api/parametros")
def listar_parametros():
    filas = get_db().execute("SELECT * FROM parametros_sistema ORDER BY clave").fetchall()
    return jsonify(ok=True, parametros=[dict(f) for f in filas])


@app.put("/api/parametros")
def actualizar_parametros():
    """Cuerpo: {"clave": valor, ...}. Se valida cada valor según su tipo."""
    data = cuerpo_json()
    if not data:
        raise ErrorValidacion("No se enviaron parámetros.")
    with transaccion() as db:
        actuales = {f["clave"]: f for f in db.execute("SELECT * FROM parametros_sistema")}
        nuevos = {}
        for clave, valor in data.items():
            if clave not in actuales:
                raise ErrorValidacion(f"Parámetro desconocido: {clave}.")
            tipo = actuales[clave]["tipo"]
            if tipo == "entero":
                nuevos[clave] = str(leer_numero(valor, clave, entero=True, minimo=0))
            elif tipo == "decimal":
                nuevos[clave] = fmt(leer_numero(valor, clave, minimo=0))
            elif tipo == "hora":
                nuevos[clave] = leer_hora(valor, clave)
            else:
                nuevos[clave] = leer_texto({"v": valor}, "v", clave, max_len=100)

        # Validaciones cruzadas sobre el conjunto resultante.
        final = {k: convertir_parametro(nuevos.get(k, f["valor"]), f["tipo"]) for k, f in actuales.items()}
        if final.get("hora_apertura", "00:00") >= final.get("hora_cierre", "23:59"):
            raise ErrorValidacion("La hora de apertura debe ser anterior a la de cierre.")
        if final.get("modo_traslape") not in (None, "estricto", "capacidad"):
            raise ErrorValidacion("modo_traslape solo admite 'estricto' o 'capacidad'.")
        if final.get("max_prestamos_activos", 1) < 1:
            raise ErrorValidacion("max_prestamos_activos debe ser al menos 1.")

        for clave, valor in nuevos.items():
            db.execute("UPDATE parametros_sistema SET valor = ?, actualizado_en = ? WHERE clave = ?",
                       (valor, ahora(), clave))
    return jsonify(ok=True, mensaje=f"Se actualizaron {len(nuevos)} parámetro(s).")


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------
if not os.path.exists(app.config["DATABASE"]):
    inicializar_bd()

if __name__ == "__main__":
    print(f"Base de datos: {app.config['DATABASE']}")
    print("Abra http://127.0.0.1:5000 en su navegador (Ctrl+C para detener).")
    app.run(debug=True)
