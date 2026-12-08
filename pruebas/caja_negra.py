"""Ejecuta los casos del Plan de Pruebas de Caja Negra contra el servidor HTTP real."""
import json, sys, threading, urllib.request, urllib.error, datetime, sqlite3
B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5066"
DB = sys.argv[2] if len(sys.argv) > 2 else None
D3 = (datetime.date.today()+datetime.timedelta(days=3)).isoformat()
D4 = (datetime.date.today()+datetime.timedelta(days=4)).isoformat()
HOY = datetime.date.today().isoformat()
R = []
def req(m, u, body=None):
    r = urllib.request.Request(B+u, method=m, data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r) as x: return x.status, json.loads(x.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
art = lambda i: req("GET", f"/api/articulos/{i}")[1]["articulo"]
def prestar(u, items, **kw): return req("POST", "/api/prestamos", {"usuario_id": u, "articulos": items, **kw})
def sol(hi, hf, fecha=D3, aid=12, cant=1, doc=4):
    return req("POST", "/api/solicitudes", {"docente_id": doc, "nombre_practica": "Prueba", "asignatura": "Física",
            "num_alumnos": 10, "fecha_practica": fecha, "hora_inicio": hi, "hora_fin": hf,
            "articulos": [{"articulo_id": aid, "cantidad": cant}]})
def caso(id_, esperado, st, data, extra=""):
    msg = data.get("mensaje") or data.get("error") or ""
    det = data.get("detalles") or []
    if det: msg += " | " + det[0]
    ok = st == esperado
    R.append({"id": id_, "esperado": esperado, "obtenido": st, "mensaje": msg[:220], "extra": extra, "pasa": ok})
    print(("PASA " if ok else "FALLA"), id_, st, msg[:120], extra)

# ---------- CP-01 última unidad (bureta id 8, 1 pieza)
st,d = prestar(3, [{"articulo_id": 8, "cantidad": 2}]); caso("CP-01.1", 409, st, d, f"disp={art(8)['existencia_disponible']}")
st,d = prestar(3, [{"articulo_id": 8, "cantidad": 1}, {"articulo_id": 8, "cantidad": 1}]); caso("CP-01.2", 409, st, d)
st,d = prestar(3, [{"articulo_id": 8, "cantidad": 0}]); caso("CP-01.3", 400, st, d)
st,d = prestar(3, [{"articulo_id": 8, "cantidad": -1}]); caso("CP-01.4", 400, st, d)
st,d = prestar(3, [{"articulo_id": 8, "cantidad": 0.5}]); caso("CP-01.5", 400, st, d)
st,d = prestar(3, [{"articulo_id": 8, "cantidad": 1}]); p1 = d.get("prestamo", {})
caso("CP-01.6", 201, st, d, f"disp={art(8)['existencia_disponible']}; alertas={len(d.get('alertas',[]))}")
st,d = prestar(6, [{"articulo_id": 8, "cantidad": 1}]); caso("CP-01.7", 409, st, d, f"disp={art(8)['existencia_disponible']}")
st,d = req("POST", f"/api/prestamos/{p1['id']}/devolucion", {"renglones": [{"detalle_id": p1['detalle'][0]['id'], "bueno": 1}]})
caso("CP-01.8", 200, st, d, f"disp={art(8)['existencia_disponible']}")
st,d = prestar(6, [{"articulo_id": 8, "cantidad": 1}]); p2 = d.get("prestamo", {}); caso("CP-01.9", 201, st, d)
req("POST", f"/api/prestamos/{p2['id']}/devolucion", {"renglones": [{"detalle_id": p2['detalle'][0]['id'], "bueno": 1}]})
# Partición con varias unidades: vasos C-001, disponible 28
st,d = prestar(1, [{"articulo_id": 5, "cantidad": 29}]); caso("CP-01.10", 409, st, d, f"disp={art(5)['existencia_disponible']}")
st,d = prestar(1, [{"articulo_id": 5, "cantidad": 28}]); caso("CP-01.11", 201, st, d, f"disp={art(5)['existencia_disponible']}")

# ---------- CP-02 reactivo hasta cero (NaCl id 1: 500 g, mínimo 100)
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 500.5}]); caso("CP-02.1", 409, st, d, f"disp={art(1)['existencia_disponible']}")
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 399.5}]); caso("CP-02.2", 201, st, d, f"disp={art(1)['existencia_disponible']}; alertas={len(d.get('alertas',[]))}")
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 0.5}]); a = d.get('alertas',[])
caso("CP-02.3", 201, st, d, f"disp={art(1)['existencia_disponible']}; alerta={a[0]['mensaje'][:60] if a else 'ninguna'}")
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 100}]); a = d.get('alertas',[])
caso("CP-02.4", 201, st, d, f"disp={art(1)['existencia_disponible']}; total={art(1)['existencia_total']}; alerta={'sí' if a else 'no'}; estado={d.get('prestamo',{}).get('estado')}")
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 0.001}]); caso("CP-02.5", 409, st, d, f"disp={art(1)['existencia_disponible']}")
st,d = prestar(3, [{"articulo_id": 1, "cantidad": 1}]); caso("CP-02.6", 409, st, d, f"disp={art(1)['existencia_disponible']}")
if DB:
    con = sqlite3.connect(DB)
    try:
        con.execute("UPDATE articulos SET existencia_disponible = -1 WHERE id = 1"); con.commit(); r = "ACEPTADO"
    except sqlite3.IntegrityError as e: r = "RECHAZADO: " + str(e)[:60]
    con.close()
    R.append({"id": "CP-02.7", "esperado": "CHECK rechaza", "obtenido": r, "mensaje": "", "extra": "", "pasa": r.startswith("RECHAZADO")})
    print("CP-02.7", r)

# ---------- CP-03 traslapes (osciloscopio id 12; solicitud #2 lo reserva D3 08:00-10:00)
for cid, hi, hf, esp in [("CP-03.1","09:00","11:00",409),("CP-03.2","07:00","08:30",409),("CP-03.3","08:30","09:30",409),
                         ("CP-03.4","07:00","11:00",409),("CP-03.5","08:00","10:00",409),("CP-03.6","10:00","11:00",201),
                         ("CP-03.7","07:00","08:00",201)]:
    st,d = sol(hi, hf); caso(cid, esp, st, d, f"{hi}-{hf}")
st,d = sol("08:00","10:00", fecha=D4); caso("CP-03.8", 201, st, d, "misma hora, otra fecha")
st,d = prestar(3, [{"articulo_id": 12, "cantidad": 1}], fecha_uso=D3, hora_inicio="10:30", hora_fin="12:00"); caso("CP-03.9", 409, st, d, "préstamo vs solicitud")
st,d = prestar(3, [{"articulo_id": 13, "cantidad": 1}]); caso("CP-03.10", 400, st, d, "sin horas")
st,d = prestar(3, [{"articulo_id": 10, "cantidad": 1}], fecha_uso=HOY, hora_inicio="09:00", hora_fin="11:00"); caso("CP-03.11", 201, st, d)
st,d = prestar(1, [{"articulo_id": 11, "cantidad": 1}], fecha_uso=HOY, hora_inicio="09:00", hora_fin="11:00"); caso("CP-03.12", 201, st, d, "centrífuga (general)")

# ---------- CP-04 devolución dañada y préstamo con adeudo (usuario 3 María)
st,d = prestar(3, [{"articulo_id": 6, "cantidad": 3}]); p = d["prestamo"]; caso("CP-04.1", 201, st, d, f"total={art(6)['existencia_total']}; disp={art(6)['existencia_disponible']}")
st,d = req("POST", f"/api/prestamos/{p['id']}/devolucion", {"renglones": [{"detalle_id": p['detalle'][0]['id'], "bueno": 1, "danado": 1, "faltante": 1, "observaciones": "Base estrellada"}]})
caso("CP-04.2", 200, st, d, f"adeudos={len(d.get('adeudos_generados',[]))}; total={art(6)['existencia_total']}; disp={art(6)['existencia_disponible']}; estado={d.get('prestamo',{}).get('estado')}")
ads = [a["id"] for a in d.get("adeudos_generados", [])]
st,d = prestar(3, [{"articulo_id": 7, "cantidad": 1}]); caso("CP-04.3", 409, st, d)
st,d = req("GET", "/api/usuarios/3/estado"); caso("CP-04.4", 200, st, {"mensaje": f"puede_recibir_prestamo={d['puede_recibir_prestamo']}; " + "; ".join(d['motivos'])})
st,d = sol("12:00","13:00", fecha=D4, aid=6, doc=4)  # docente sin adeudo, control
st,d = req("POST", "/api/prestamos/2/devolucion", {"renglones": [{"detalle_id": 2, "bueno": 3}]}); caso("CP-04.5", 409, st, d)
st,d = req("POST", f"/api/adeudos/{ads[0]}/liquidar", {"forma": "reposicion"}); caso("CP-04.6", 200, st, d, f"total={art(6)['existencia_total']}")
st,d = prestar(3, [{"articulo_id": 7, "cantidad": 1}]); caso("CP-04.7", 409, st, d)
st,d = req("POST", f"/api/adeudos/{ads[1]}/liquidar", {"forma": "pago"}); caso("CP-04.8", 200, st, d)
st,d = prestar(3, [{"articulo_id": 7, "cantidad": 1}]); caso("CP-04.9", 201, st, d)

# ---------- CP-05 concurrencia
def simultaneas(fns):
    bar = threading.Barrier(len(fns)); out = [None]*len(fns)
    def run(i):
        bar.wait(); out[i] = fns[i]()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(len(fns))]
    [t.start() for t in ts]; [t.join() for t in ts]; return out
ganadores = []; rondas = 30; motivos = []; gan = []
for k in range(rondas):
    out = simultaneas([lambda: prestar(4, [{"articulo_id": 8, "cantidad": 1}]), lambda: prestar(5, [{"articulo_id": 8, "cantidad": 1}])])
    gan.append([4, 5][[o[0] for o in out].index(201)] if 201 in [o[0] for o in out] else None)
    cods = sorted(o[0] for o in out); ganadores.append(cods)
    motivos += [(o[1].get('detalles') or [o[1].get('error')])[0] for o in out if o[0] == 409]
    for o in out:
        if o[0] == 201:
            pr = o[1]["prestamo"]; req("POST", f"/api/prestamos/{pr['id']}/devolucion", {"renglones": [{"detalle_id": pr['detalle'][0]['id'], "bueno": 1}]})
ok = all(c == [201, 409] for c in ganadores) and all('Existencia insuficiente' in m for m in motivos)
R.append({"id": "CP-05.1", "esperado": "1×201 + 1×409 en cada ronda", "obtenido": f"{sum(c==[201,409] for c in ganadores)}/{rondas} rondas con exactamente un ganador",
          "mensaje": f"{sum('Existencia insuficiente' in m for m in motivos)}/{len(motivos)} rechazos por existencia insuficiente", "extra": f"disp final={art(8)['existencia_disponible']}; ganó docente 4: {gan.count(4)} veces, docente 5: {gan.count(5)} veces", "pasa": ok}); print("CP-05.1", ganadores[:5], ok)
# reactivo: NaOH id 3 (120 g): dos peticiones simultáneas de 120 g
out = simultaneas([lambda: prestar(4, [{"articulo_id": 3, "cantidad": 120}]), lambda: prestar(5, [{"articulo_id": 3, "cantidad": 120}])])
cods = sorted(o[0] for o in out)
R.append({"id": "CP-05.2", "esperado": "[201, 409]", "obtenido": str(cods), "mensaje": [(o[1].get('detalles') or [o[1].get('error')])[0] for o in out if o[0]==409][0] if 409 in cods else "",
          "extra": f"disp={art(3)['existencia_disponible']}", "pasa": cods == [201, 409] and all('Existencia insuficiente' in (o[1].get('detalles') or [''])[0] for o in out if o[0]==409)}); print("CP-05.2", cods, art(3)['existencia_disponible'])
# 5 ventanillas a la vez por la bureta
out = simultaneas([lambda u=u: prestar(u, [{"articulo_id": 8, "cantidad": 1}]) for u in (3, 4, 5, 6)])
cods = sorted(o[0] for o in out)
m3 = [(o[1].get('detalles') or [o[1].get('error')])[0] for o in out if o[0] == 409]
R.append({"id": "CP-05.3", "esperado": "1×201 y 3×409", "obtenido": str(cods), "mensaje": f"{sum('Existencia insuficiente' in m for m in m3)}/{len(m3)} rechazos por existencia insuficiente", "extra": f"disp={art(8)['existencia_disponible']}",
          "pasa": cods.count(201) == 1 and all("Existencia insuficiente" in m for m in m3)}); print("CP-05.3", cods)
# dos solicitudes de práctica simultáneas por el mismo equipo y horario (balanza analítica id 14, D4 15-17)
out = simultaneas([lambda: sol("15:00","17:00", fecha=D4, aid=14, doc=4), lambda: sol("15:00","17:00", fecha=D4, aid=14, doc=5)])
cods = sorted(o[0] for o in out)
R.append({"id": "CP-05.4", "esperado": "[201, 409]", "obtenido": str(cods), "mensaje": [o[1].get('detalles',[''])[0] for o in out if o[0]==409][0][:200] if 409 in cods else "",
          "extra": "", "pasa": cods == [201, 409]}); print("CP-05.4", cods)
# CP-05.5: dos solicitudes de práctica simultáneas por la última pieza de un artículo SIN control de horario
st,d = req("POST", "/api/articulos", {"clave": "C-099", "nombre": "Pipeta volumétrica 10 mL (prueba)", "categoria": "cristaleria",
       "unidad": "pieza", "existencia_total": 1, "existencia_minima": 0, "ubicacion": "Anaquel de pruebas"})
aid = d["articulo"]["id"]
out = simultaneas([lambda: sol("12:00","14:00", fecha=D3, aid=aid, doc=4), lambda: sol("12:00","14:00", fecha=D3, aid=aid, doc=5)])
cods = sorted(o[0] for o in out)
entregas = []
for o in out:
    if o[0] == 201:
        sid = o[1]["solicitud"]["id"]; req("PATCH", f"/api/solicitudes/{sid}/estado", {"estado": "aprobada"})
        entregas.append(req("POST", "/api/prestamos", {"solicitud_id": sid})[0])
R.append({"id": "CP-05.5", "esperado": "[201, 409]", "obtenido": str(cods), "mensaje": f"entregas en ventanilla: {entregas}",
          "extra": "DEF-01" if cods != [201, 409] else "", "pasa": cods == [201, 409]}); print("CP-05.5", cods, "entregas", entregas)
json.dump(R, open("/home/claude/pruebas/resultados.json", "w"), ensure_ascii=False, indent=1)
print("TOTAL", sum(r["pasa"] for r in R), "/", len(R))
