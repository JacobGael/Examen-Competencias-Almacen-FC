"""
Pruebas automáticas de las reglas de negocio.

Ejecutar desde la carpeta del proyecto:
    python -m unittest discover -s tests -v

Cada prueba trabaja sobre una base de datos temporal recién creada con
schema.sql, así que nunca toca su almacen.db.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
_TMP = tempfile.mkdtemp()
os.environ["ALMACEN_DB"] = os.path.join(_TMP, "prueba.db")

import app as servidor  # noqa: E402

EN_3_DIAS = (date.today() + timedelta(days=3)).isoformat()
HOY = date.today().isoformat()


class ReglasDeNegocio(unittest.TestCase):
    def setUp(self):
        servidor.inicializar_bd(os.environ["ALMACEN_DB"])
        self.c = servidor.app.test_client()

    # -- utilidades ---------------------------------------------------------
    def prestar(self, usuario_id, articulos, **extra):
        return self.c.post("/api/prestamos", json={"usuario_id": usuario_id, "articulos": articulos, **extra})

    def articulo(self, aid):
        return self.c.get(f"/api/articulos/{aid}").get_json()["articulo"]

    # -- Regla 1: no superar la existencia disponible ------------------------
    def test_ultima_unidad_si_se_presta_y_la_adicional_se_rechaza(self):
        r = self.prestar(3, [{"articulo_id": 8, "cantidad": 1}])          # bureta: 1 unidad
        self.assertEqual(r.status_code, 201, r.get_json())
        r = self.prestar(6, [{"articulo_id": 8, "cantidad": 1}])
        self.assertEqual(r.status_code, 409)
        self.assertIn("Existencia insuficiente", r.get_json()["detalles"][0])

    def test_cantidad_mayor_a_la_disponible_se_rechaza_sin_cambios(self):
        r = self.prestar(3, [{"articulo_id": 5, "cantidad": 29}])         # hay 28 disponibles
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.articulo(5)["existencia_disponible"], 28)

    def test_renglones_duplicados_se_suman(self):
        r = self.prestar(3, [{"articulo_id": 8, "cantidad": 1}, {"articulo_id": 8, "cantidad": 1}])
        self.assertEqual(r.status_code, 409)

    # -- Regla 2: traslapes de equipos de medición / ópticos -----------------
    def test_traslape_osciloscopio_bloqueado(self):
        # La solicitud #2 reserva el osciloscopio de 08:00 a 10:00 en 3 días.
        r = self.prestar(3, [{"articulo_id": 12, "cantidad": 1}],
                         fecha_uso=EN_3_DIAS, hora_inicio="09:00", hora_fin="11:00")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Traslape", r.get_json()["detalles"][0])

    def test_horarios_contiguos_no_se_traslapan(self):
        r = self.prestar(3, [{"articulo_id": 12, "cantidad": 1}],
                         fecha_uso=EN_3_DIAS, hora_inicio="10:00", hora_fin="11:00")
        self.assertEqual(r.status_code, 201, r.get_json())

    def test_equipo_con_horario_exige_horas(self):
        r = self.prestar(3, [{"articulo_id": 13, "cantidad": 1}])
        self.assertEqual(r.status_code, 400)

    def test_traslape_entre_prestamos_mismo_dia(self):
        r = self.prestar(3, [{"articulo_id": 10, "cantidad": 1}], fecha_uso=HOY, hora_inicio="09:00", hora_fin="11:00")
        self.assertEqual(r.status_code, 201)
        r = self.prestar(1, [{"articulo_id": 10, "cantidad": 1}], fecha_uso=HOY, hora_inicio="10:30", hora_fin="12:00")
        self.assertEqual(r.status_code, 409)

    def test_modo_capacidad_permite_si_hay_unidades(self):
        # Microscopios: 6 en total, 4 reservados de 10:00 a 12:00 por la solicitud #1.
        r = self.prestar(3, [{"articulo_id": 9, "cantidad": 2}], fecha_uso=EN_3_DIAS, hora_inicio="11:00", hora_fin="12:00")
        self.assertEqual(r.status_code, 409)                              # estricto
        self.c.put("/api/parametros", json={"modo_traslape": "capacidad"})
        r = self.prestar(3, [{"articulo_id": 9, "cantidad": 2}], fecha_uso=EN_3_DIAS, hora_inicio="11:00", hora_fin="12:00")
        self.assertEqual(r.status_code, 201, r.get_json())

    # -- Regla 3: reactivos sin negativos y alerta de mínimo -----------------
    def test_reactivo_no_queda_negativo_y_alerta_minimo(self):
        r = self.prestar(3, [{"articulo_id": 1, "cantidad": 500.5}])      # NaCl: 500 g
        self.assertEqual(r.status_code, 409)
        r = self.prestar(3, [{"articulo_id": 1, "cantidad": 400}])        # deja 100 = mínimo
        datos = r.get_json()
        self.assertEqual(r.status_code, 201, datos)
        self.assertEqual(self.articulo(1)["existencia_disponible"], 100)
        self.assertTrue(any("llegó a" in a["mensaje"] for a in datos["alertas"]))
        self.assertEqual(datos["prestamo"]["estado"], "devuelto")          # reactivo consumido

    # -- Regla 4: devolución dañada/faltante -> adeudo -----------------------
    def test_devolucion_danada_genera_adeudo_y_bloquea(self):
        r = self.prestar(3, [{"articulo_id": 6, "cantidad": 3}])          # 3 matraces
        p = r.get_json()["prestamo"]
        did = p["detalle"][0]["id"]
        r = self.c.post(f"/api/prestamos/{p['id']}/devolucion",
                        json={"renglones": [{"detalle_id": did, "bueno": 1, "danado": 1, "faltante": 1}]})
        datos = r.get_json()
        self.assertEqual(r.status_code, 200, datos)
        self.assertEqual(len(datos["adeudos_generados"]), 2)
        self.assertEqual(datos["prestamo"]["estado"], "devuelto_con_incidencias")
        art = self.articulo(6)
        self.assertEqual(art["existencia_total"], 18)                      # 20 - 2 fuera de servicio
        self.assertEqual(art["existencia_disponible"], 18)                 # 17 + 1 bueno
        # Regla 5: ya no puede pedir prestado.
        r = self.prestar(3, [{"articulo_id": 5, "cantidad": 1}])
        self.assertEqual(r.status_code, 409)
        self.assertIn("adeudo", r.get_json()["error"])

    def test_no_se_devuelve_mas_de_lo_pendiente(self):
        r = self.c.post("/api/prestamos/2/devolucion", json={"renglones": [{"detalle_id": 2, "bueno": 3}]})
        self.assertEqual(r.status_code, 409)

    # -- Regla 5: usuario con adeudo bloqueado; liquidar desbloquea ----------
    def test_usuario_con_adeudo_bloqueado_y_liquidacion(self):
        r = self.prestar(2, [{"articulo_id": 5, "cantidad": 1}])          # Luis tiene adeudo
        self.assertEqual(r.status_code, 409)
        r = self.c.post("/api/adeudos/1/liquidar", json={"forma": "reposicion"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.articulo(7)["existencia_total"], 16)         # la probeta repuesta entra
        r = self.prestar(2, [{"articulo_id": 5, "cantidad": 1}])
        self.assertEqual(r.status_code, 201)

    # -- Regla 6: externos requieren responsable e institución ---------------
    def test_externo_requiere_responsable_e_institucion(self):
        r = self.c.post("/api/usuarios", json={"tipo": "externo", "nombre": "Pedro", "identificador": "X-1",
                                               "responsable_academico": "Dra. Gómez"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("institución", r.get_json()["error"])
        r = self.c.post("/api/usuarios", json={"tipo": "externo", "nombre": "Pedro", "identificador": "X-1",
                                               "responsable_academico": "Dra. Gómez", "institucion_procedencia": "CBT 12"})
        self.assertEqual(r.status_code, 201)

    # -- Regla 7: parámetros leídos de la BD ---------------------------------
    def test_parametros_controlan_minimo_y_plazo(self):
        self.assertFalse(self.articulo(4)["alerta_minimo"])                # etanol 2000 mL, mínimo 5
        self.c.put("/api/parametros", json={"existencia_minima_default": 2500, "plazo_dias_estudiante": 7})
        self.assertTrue(self.articulo(4)["alerta_minimo"])
        r = self.prestar(3, [{"articulo_id": 5, "cantidad": 1}])
        esperado = (date.today() + timedelta(days=7)).isoformat()
        self.assertEqual(r.get_json()["prestamo"]["fecha_limite"], esperado)

    def test_parametro_invalido_rechazado(self):
        r = self.c.put("/api/parametros", json={"hora_apertura": "22:00"})
        self.assertEqual(r.status_code, 400)

    # -- M3: solicitudes de práctica ----------------------------------------
    def test_solicitud_practica_valida_y_traslape(self):
        base = {"docente_id": 4, "nombre_practica": "Mitosis", "asignatura": "Biología", "num_alumnos": 20,
                "fecha_practica": EN_3_DIAS, "hora_inicio": "12:00", "hora_fin": "14:00",
                "articulos": [{"articulo_id": 10, "cantidad": 1}]}
        r = self.c.post("/api/solicitudes", json=base)
        self.assertEqual(r.status_code, 201, r.get_json())
        r = self.c.post("/api/solicitudes", json={**base, "hora_inicio": "13:00", "hora_fin": "15:00"})
        self.assertEqual(r.status_code, 409)

    def test_solicitud_requiere_anticipacion_y_docente(self):
        base = {"docente_id": 4, "nombre_practica": "X", "asignatura": "Y", "num_alumnos": 5,
                "fecha_practica": HOY, "hora_inicio": "12:00", "hora_fin": "13:00",
                "articulos": [{"articulo_id": 6, "cantidad": 1}]}
        self.assertEqual(self.c.post("/api/solicitudes", json=base).status_code, 409)
        r = self.c.post("/api/solicitudes", json={**base, "docente_id": 1, "fecha_practica": EN_3_DIAS})
        self.assertEqual(r.status_code, 409)

    def test_entrega_de_solicitud_aprobada(self):
        r = self.c.post("/api/prestamos", json={"solicitud_id": 2})
        self.assertEqual(r.status_code, 409)                               # aún pendiente
        self.c.patch("/api/solicitudes/2/estado", json={"estado": "aprobada"})
        r = self.c.post("/api/prestamos", json={"solicitud_id": 2})
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertEqual(self.articulo(12)["existencia_disponible"], 0)

    # -- M1: edición de inventario ------------------------------------------
    def test_editar_total_no_puede_ser_menor_a_lo_prestado(self):
        a = self.articulo(5)
        a["existencia_total"] = 1                                          # hay 2 prestados
        r = self.c.put("/api/articulos/5", json=a)
        self.assertEqual(r.status_code, 409)
        a["existencia_total"] = 40
        r = self.c.put("/api/articulos/5", json=a)
        self.assertEqual(r.get_json()["articulo"]["existencia_disponible"], 38)


if __name__ == "__main__":
    unittest.main(verbosity=2)
