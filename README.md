# Almacén de Ciencias: inventario y préstamos

Aplicación web local para gestionar el inventario unificado (reactivos, cristalería, equipo de biología y de física), a los prestatarios, las solicitudes de práctica docente y las entregas y devoluciones de un almacén universitario de ciencias.

**Tecnología:** Python 3.10+ · Flask · SQLite · HTML/CSS/JavaScript sin librerías.

---

## 1. Estructura del proyecto

```
almacen-ciencias/
├── app.py               # Servidor Flask: API JSON + reglas de negocio
├── schema.sql           # Tablas, restricciones, índices y datos de prueba
├── requirements.txt     # Dependencias (solo Flask)
├── templates/
│   └── index.html       # Pantallas: Almacenista, Administradora, Docente
├── static/
│   ├── styles.css       # Estilos
│   └── app.js           # Lógica de la interfaz (fetch a la API)
└── tests/
    └── test_reglas.py   # 19 pruebas automáticas de las reglas de negocio
```

`almacen.db` se crea sola la primera vez que arranca la aplicación.

---

## 2. Instalación y ejecución paso a paso

### Requisitos previos
- **Python 3.10 o superior.** Verifíquelo con `python --version` (en macOS/Linux puede ser `python3 --version`). Si no lo tiene, descárguelo de python.org; en Windows, marque **"Add Python to PATH"** durante la instalación.

### Windows (PowerShell o CMD)
```powershell
cd ruta\a\almacen-ciencias
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
> Si PowerShell bloquea la activación del entorno, ejecute una vez:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

### macOS / Linux
```bash
cd ruta/a/almacen-ciencias
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

### Abrir la aplicación
Abra **http://127.0.0.1:5000** en su navegador. Para detener el servidor, presione `Ctrl + C` en la terminal.

### Comandos útiles
| Acción | Comando (con el entorno activado) |
|---|---|
| Reiniciar la BD con datos de prueba | `flask --app app init-db` |
| Ejecutar las pruebas automáticas | `python -m unittest discover -s tests -v` |
| Usar otra base de datos | variable de entorno `ALMACEN_DB=ruta/otra.db` |
| Salir del entorno virtual | `deactivate` |

---

## 3. Modelo de datos (schema.sql)

| Tabla | Propósito |
|---|---|
| `parametros_sistema` | Valores operativos editables (mínimo por defecto, plazos, horario, modo de traslape…). |
| `usuarios` | Estudiantes, docentes y externos. Un `CHECK` obliga a que los externos tengan responsable e institución. |
| `articulos` | Inventario unificado con `existencia_total`, `existencia_disponible`, `existencia_minima`, `ubicacion` y `subtipo` (`general`, `medicion`, `optico`). Los `CHECK` impiden existencias negativas y que lo disponible supere el total. |
| `solicitudes_practica` + `detalle_solicitud` | Prácticas docentes con fecha, rango de horas y artículos solicitados. |
| `prestamos` + `detalle_prestamo` | Entregas; cada renglón registra cuántas piezas volvieron en estado Bueno, Dañado o Faltante. |
| `adeudos` | Generados automáticamente; un adeudo `activo` bloquea a la persona. |

Se agregó `detalle_solicitud` porque una práctica pide varios artículos (relación 1:N).

### Datos de prueba incluidos
- **Luis Ramírez (2021002)** tiene un adeudo activo, así que la ventanilla lo bloquea.
- La **Bureta 50 mL (C-004)** tiene 1 sola unidad: la primera se presta y la segunda se rechaza.
- El **Hidróxido de sodio (R-003)** ya está por debajo de su mínimo y genera alerta.
- La **solicitud #2** reserva el osciloscopio (F-001) de 08:00 a 10:00 dentro de 3 días: pedirlo de 09:00 a 11:00 ese día marca traslape.
- **Ana Torres** tiene un préstamo activo de 2 vasos de precipitado, listo para registrar su devolución.
- **Carlos Mendoza** es un externo con su responsable académico y su institución completos.

---

## 4. Reglas de negocio implementadas en el backend

Todas se validan en `app.py`, aunque alguien llame a la API sin pasar por la interfaz. Cada operación que mueve existencias corre en una transacción `BEGIN IMMEDIATE`: si una sola validación falla, no se guarda nada.

| # | Regla | Dónde |
|---|---|---|
| 1 | **No superar la disponible.** Si hay 1 unidad, se presta; la siguiente petición se rechaza (HTTP 409). Los renglones repetidos se suman antes de validar. | `errores_disponibilidad()` |
| 2 | **Sin traslapes de horario** para equipos `medicion` u `optico` en la misma fecha. Se revisan las solicitudes pendientes/aprobadas y los préstamos activos. Dos intervalos se cruzan si `inicio_A < fin_B` y `inicio_B < fin_A`, así que 10:00–12:00 y 12:00–13:00 **no** se cruzan. Estos equipos exigen fecha y horas. | `buscar_traslapes()`, `errores_traslape()` |
| 3 | **Sin existencias negativas.** Hay validación previa, un `UPDATE … WHERE existencia_disponible >= cantidad` que aborta si otra ventanilla ganó la última unidad, y un `CHECK` en la BD. Se emite **alerta** cuando la disponible **llega o baja** del mínimo. Los reactivos se tratan como consumibles: salen del disponible y del total al entregarse. | `crear_prestamo()`, `alertas_existencia()` |
| 4 | **Devolución Dañado/Faltante:** se crea un adeudo ligado a la persona, el préstamo y el artículo. La unidad **no regresa** a la existencia disponible (ya se había restado al prestarla) y además se descuenta del total porque sale de servicio. Así no se resta dos veces. | `registrar_devolucion()` |
| 5 | **Bloqueo por adeudo activo** en préstamos directos, entregas de prácticas y nuevas solicitudes. Liquidar por *reposición* reintegra la pieza al inventario. | `validar_usuario_habilitado()`, `liquidar_adeudo()` |
| 6 | **Externos** requieren responsable académico e institución (en la API y con un `CHECK` en la BD). | `leer_datos_usuario()` |
| 7 | **Parámetros desde la BD:** `existencia_minima_default`, `plazo_dias_estudiante/docente/externo`, `dias_anticipacion_practica`, `max_prestamos_activos`, `hora_apertura`, `hora_cierre` y `modo_traslape`. | `parametro()` |

**Modo de traslape:** con `estricto` (el valor por defecto), cualquier cruce de horario bloquea el equipo. Con `capacidad`, el préstamo se permite mientras las unidades ocupadas en ese horario más las solicitadas no rebasen el total. Esto sirve, por ejemplo, para 6 microscopios repartidos entre grupos.

---

## 5. API (resumen)

| Método | Ruta | Uso |
|---|---|---|
| GET/POST | `/api/articulos` | Consultar (filtros `q`, `categoria`, `alerta=1`) o dar de alta (M1) |
| GET/PUT | `/api/articulos/<id>` | Ver o editar |
| GET | `/api/alertas` | Artículos en o bajo su mínimo |
| GET/POST | `/api/usuarios` | Padrón y alta de prestatarios (M2) |
| PUT | `/api/usuarios/<id>` | Editar prestatario |
| GET | `/api/usuarios/<id>/estado` | Verificación en ventanilla |
| GET/POST | `/api/solicitudes` | Solicitudes de práctica (M3) |
| PATCH | `/api/solicitudes/<id>/estado` | Aprobar, rechazar o cancelar |
| GET/POST | `/api/prestamos` | Entregas (M4): directas o `{"solicitud_id": N}` |
| POST | `/api/prestamos/<id>/devolucion` | Devolución con Bueno/Dañado/Faltante |
| GET | `/api/adeudos` · POST `/api/adeudos/<id>/liquidar` | Adeudos |
| GET/PUT | `/api/parametros` | Parámetros operativos |

Los errores responden `{"ok": false, "error": "...", "detalles": [...]}` con el código 400 (datos inválidos), 404 (no existe) o 409 (regla de negocio).

---

## 6. Notas
- El selector de perfil (Almacenista, Administradora o Docente) **no es un inicio de sesión**: sirve para navegar en un equipo local de confianza. Antes de publicarla en red habría que agregar autenticación (por ejemplo, Flask-Login).
- `python app.py` arranca en modo de depuración. No lo use en un servidor público.

---

## 7. Mensajes de commit sugeridos (en orden cronológico)

1. `chore: estructura inicial del proyecto, requirements.txt y .gitignore`
2. `feat(bd): esquema relacional SQLite con restricciones CHECK e índices`
3. `feat(bd): datos de prueba iniciales y parámetros operativos del sistema`
4. `feat(api): base Flask con conexión SQLite, transacciones y errores JSON`
5. `feat(M1): alta, edición y consulta del inventario unificado con alertas de mínimo`
6. `feat(M2): registro de prestatarios con validación de terceras personas`
7. `feat(M3): solicitudes de práctica con validación de horario, anticipación y traslapes`
8. `feat(M4): entregas y devoluciones con condición, adeudos automáticos y bloqueo`
9. `feat(ui): vistas de almacenista, administradora y docente en HTML/CSS/JS`
10. `test: pruebas automáticas de reglas de negocio y documentación de uso`

Uso: `git init` una vez. Después de cada avance, ejecute `git add <archivos>` y luego `git commit -m "<mensaje>"`.
