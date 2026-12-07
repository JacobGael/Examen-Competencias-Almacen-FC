-- =====================================================================
--  Almacén Universitario de Ciencias
--  Esquema relacional (SQLite) + datos de prueba iniciales
-- ---------------------------------------------------------------------
--  Ejecutar con:  flask --app app init-db     (o se crea solo al
--  arrancar app.py si el archivo almacen.db no existe).
--  ¡ATENCIÓN! Este script BORRA y vuelve a crear todas las tablas.
-- =====================================================================

PRAGMA foreign_keys = ON;

-- Se eliminan en orden inverso a sus dependencias (hijas primero).
DROP TABLE IF EXISTS adeudos;
DROP TABLE IF EXISTS detalle_prestamo;
DROP TABLE IF EXISTS prestamos;
DROP TABLE IF EXISTS detalle_solicitud;
DROP TABLE IF EXISTS solicitudes_practica;
DROP TABLE IF EXISTS articulos;
DROP TABLE IF EXISTS usuarios;
DROP TABLE IF EXISTS parametros_sistema;

-- ---------------------------------------------------------------------
-- Parámetros operativos modificables por la Administradora.
-- El backend NUNCA usa valores fijos para estas reglas: los lee de aquí.
-- ---------------------------------------------------------------------
CREATE TABLE parametros_sistema (
    clave           TEXT PRIMARY KEY,
    valor           TEXT NOT NULL,
    tipo            TEXT NOT NULL CHECK (tipo IN ('entero', 'decimal', 'texto', 'hora')),
    descripcion     TEXT NOT NULL,
    actualizado_en  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------------------------------------------------------------------
-- Prestatarios: estudiantes, docentes y terceras personas (externos).
-- Un externo DEBE tener responsable académico e institución (CHECK).
-- ---------------------------------------------------------------------
CREATE TABLE usuarios (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo                     TEXT NOT NULL CHECK (tipo IN ('estudiante', 'docente', 'externo')),
    nombre                   TEXT NOT NULL,
    identificador            TEXT NOT NULL UNIQUE,   -- matrícula, no. de empleado o identificación oficial
    correo                   TEXT,
    telefono                 TEXT,
    carrera_o_departamento   TEXT,
    responsable_academico    TEXT,                   -- obligatorio para externos
    institucion_procedencia  TEXT,                   -- obligatorio para externos
    activo                   INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    creado_en                TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    CHECK (
        tipo <> 'externo'
        OR (length(trim(coalesce(responsable_academico, ''))) > 0
            AND length(trim(coalesce(institucion_procedencia, ''))) > 0)
    )
);

-- ---------------------------------------------------------------------
-- Inventario unificado.
--  * existencia_total      = unidades que posee el almacén.
--  * existencia_disponible = unidades físicamente en anaquel (no prestadas).
--  * existencia_minima NULL => se usa el parámetro existencia_minima_default.
--  * subtipo 'medicion' u 'optico' => el equipo se controla por horario
--    (no puede traslaparse en la misma fecha).
-- ---------------------------------------------------------------------
CREATE TABLE articulos (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    clave                  TEXT NOT NULL UNIQUE,
    nombre                 TEXT NOT NULL,
    categoria              TEXT NOT NULL CHECK (categoria IN ('reactivo', 'cristaleria', 'equipo_biologia', 'equipo_fisica')),
    subtipo                TEXT NOT NULL DEFAULT 'general' CHECK (subtipo IN ('general', 'medicion', 'optico')),
    unidad                 TEXT NOT NULL DEFAULT 'pieza',
    existencia_total       REAL NOT NULL DEFAULT 0 CHECK (existencia_total >= 0),
    existencia_disponible  REAL NOT NULL DEFAULT 0 CHECK (existencia_disponible >= 0),   -- nunca negativa
    existencia_minima      REAL CHECK (existencia_minima IS NULL OR existencia_minima >= 0),
    ubicacion              TEXT NOT NULL,
    descripcion            TEXT,
    activo                 INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    creado_en              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    actualizado_en         TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    CHECK (existencia_disponible <= existencia_total),
    CHECK (subtipo = 'general' OR categoria IN ('equipo_biologia', 'equipo_fisica'))
);

-- ---------------------------------------------------------------------
-- Solicitudes de práctica docente (fecha + rango de horas).
-- ---------------------------------------------------------------------
CREATE TABLE solicitudes_practica (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    docente_id       INTEGER NOT NULL REFERENCES usuarios(id),
    nombre_practica  TEXT NOT NULL,
    asignatura       TEXT NOT NULL,
    grupo            TEXT,
    num_alumnos      INTEGER NOT NULL CHECK (num_alumnos > 0),
    laboratorio      TEXT,
    fecha_practica   TEXT NOT NULL,                  -- AAAA-MM-DD
    hora_inicio      TEXT NOT NULL,                  -- HH:MM
    hora_fin         TEXT NOT NULL,                  -- HH:MM
    estado           TEXT NOT NULL DEFAULT 'pendiente'
                     CHECK (estado IN ('pendiente', 'aprobada', 'rechazada', 'atendida', 'cancelada')),
    observaciones    TEXT,
    motivo_rechazo   TEXT,
    creado_en        TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    CHECK (hora_inicio < hora_fin)
);

-- Artículos pedidos en cada solicitud.
CREATE TABLE detalle_solicitud (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    solicitud_id  INTEGER NOT NULL REFERENCES solicitudes_practica(id) ON DELETE CASCADE,
    articulo_id   INTEGER NOT NULL REFERENCES articulos(id),
    cantidad      REAL NOT NULL CHECK (cantidad > 0)
);

-- ---------------------------------------------------------------------
-- Préstamos (encabezado). Pueden venir de una solicitud de práctica o
-- ser préstamos directos en ventanilla.
-- ---------------------------------------------------------------------
CREATE TABLE prestamos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id     INTEGER NOT NULL REFERENCES usuarios(id),
    solicitud_id   INTEGER REFERENCES solicitudes_practica(id),
    fecha_entrega  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    fecha_uso      TEXT NOT NULL,                    -- AAAA-MM-DD
    hora_inicio    TEXT,                             -- obligatoria si hay equipos con horario
    hora_fin       TEXT,
    fecha_limite   TEXT NOT NULL,                    -- fecha_uso + plazo (parámetro)
    estado         TEXT NOT NULL DEFAULT 'activo'
                   CHECK (estado IN ('activo', 'devuelto', 'devuelto_con_incidencias')),
    entregado_por  TEXT,
    recibido_por   TEXT,
    observaciones  TEXT,
    fecha_cierre   TEXT,
    CHECK (hora_inicio IS NULL OR hora_fin IS NULL OR hora_inicio < hora_fin)
);

-- ---------------------------------------------------------------------
-- Renglones del préstamo con la condición de devolución.
-- Los reactivos se consideran consumibles: se marcan 'Consumido' al entregarse.
-- ---------------------------------------------------------------------
CREATE TABLE detalle_prestamo (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    prestamo_id       INTEGER NOT NULL REFERENCES prestamos(id) ON DELETE CASCADE,
    articulo_id       INTEGER NOT NULL REFERENCES articulos(id),
    cantidad          REAL NOT NULL CHECK (cantidad > 0),
    cant_bueno        REAL NOT NULL DEFAULT 0 CHECK (cant_bueno >= 0),
    cant_danado       REAL NOT NULL DEFAULT 0 CHECK (cant_danado >= 0),
    cant_faltante     REAL NOT NULL DEFAULT 0 CHECK (cant_faltante >= 0),
    cant_consumida    REAL NOT NULL DEFAULT 0 CHECK (cant_consumida >= 0),
    condicion         TEXT NOT NULL DEFAULT 'Pendiente'
                      CHECK (condicion IN ('Pendiente', 'Bueno', 'Dañado', 'Faltante', 'Mixta', 'Consumido')),
    fecha_devolucion  TEXT,
    observaciones     TEXT,
    CHECK (cant_bueno + cant_danado + cant_faltante + cant_consumida <= cantidad)
);

-- ---------------------------------------------------------------------
-- Adeudos generados automáticamente por devoluciones Dañado/Faltante.
-- Un adeudo 'activo' bloquea nuevos préstamos del usuario.
-- ---------------------------------------------------------------------
CREATE TABLE adeudos (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id          INTEGER NOT NULL REFERENCES usuarios(id),
    prestamo_id         INTEGER NOT NULL REFERENCES prestamos(id),
    detalle_id          INTEGER NOT NULL REFERENCES detalle_prestamo(id),
    articulo_id         INTEGER NOT NULL REFERENCES articulos(id),
    cantidad            REAL NOT NULL CHECK (cantidad > 0),
    motivo              TEXT NOT NULL CHECK (motivo IN ('Dañado', 'Faltante')),
    descripcion         TEXT,
    estado              TEXT NOT NULL DEFAULT 'activo' CHECK (estado IN ('activo', 'liquidado')),
    creado_en           TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    liquidado_en        TEXT,
    forma_liquidacion   TEXT CHECK (forma_liquidacion IS NULL OR forma_liquidacion IN ('reposicion', 'pago', 'condonacion')),
    notas_liquidacion   TEXT
);

-- Índices para las consultas más frecuentes.
CREATE INDEX idx_articulos_categoria     ON articulos(categoria);
CREATE INDEX idx_solicitudes_fecha       ON solicitudes_practica(fecha_practica, estado);
CREATE INDEX idx_detalle_sol_articulo    ON detalle_solicitud(articulo_id);
CREATE INDEX idx_prestamos_usuario       ON prestamos(usuario_id, estado);
CREATE INDEX idx_prestamos_fecha_uso     ON prestamos(fecha_uso, estado);
CREATE INDEX idx_detalle_prest_articulo  ON detalle_prestamo(articulo_id);
CREATE INDEX idx_adeudos_usuario         ON adeudos(usuario_id, estado);

-- =====================================================================
--  DATOS DE PRUEBA
-- =====================================================================

INSERT INTO parametros_sistema (clave, valor, tipo, descripcion) VALUES
 ('existencia_minima_default',  '5',        'decimal', 'Existencia mínima que se aplica a los artículos que no tienen una propia.'),
 ('plazo_dias_estudiante',      '1',        'entero',  'Días naturales para devolver un préstamo (estudiantes).'),
 ('plazo_dias_docente',         '3',        'entero',  'Días naturales para devolver un préstamo (docentes).'),
 ('plazo_dias_externo',         '1',        'entero',  'Días naturales para devolver un préstamo (terceras personas).'),
 ('dias_anticipacion_practica', '1',        'entero',  'Días mínimos de anticipación para solicitar una práctica.'),
 ('max_prestamos_activos',      '3',        'entero',  'Préstamos directos simultáneos permitidos por persona.'),
 ('hora_apertura',              '07:00',    'hora',    'Hora de apertura del almacén.'),
 ('hora_cierre',                '21:00',    'hora',    'Hora de cierre del almacén.'),
 ('modo_traslape',              'estricto', 'texto',   'estricto = cualquier traslape bloquea el equipo; capacidad = se permite mientras haya unidades suficientes.');

-- Prestatarios
INSERT INTO usuarios (id, tipo, nombre, identificador, correo, telefono, carrera_o_departamento, responsable_academico, institucion_procedencia) VALUES
 (1, 'estudiante', 'Ana Torres Ruiz',        '2021001',    'ana.torres@alumnos.uni.mx',   '664-100-0001', 'Lic. en Química',  NULL, NULL),
 (2, 'estudiante', 'Luis Ramírez Soto',      '2021002',    'luis.ramirez@alumnos.uni.mx', '664-100-0002', 'Lic. en Biología', NULL, NULL),
 (3, 'estudiante', 'María Fernández Gil',    '2022003',    'maria.fdz@alumnos.uni.mx',    '664-100-0003', 'Lic. en Física',   NULL, NULL),
 (4, 'docente',    'Dra. Patricia Gómez Lara','EMP-1001',  'pgomez@uni.mx',               '664-200-1001', 'Depto. de Biología', NULL, NULL),
 (5, 'docente',    'Mtro. Jorge Herrera Paz', 'EMP-1002',  'jherrera@uni.mx',             '664-200-1002', 'Depto. de Física',   NULL, NULL),
 (6, 'externo',    'Carlos Mendoza Ríos',     'INE-MERC850101', 'cmendoza@correo.com',    '664-300-0006', NULL,
     'Dra. Patricia Gómez Lara', 'Centro de Bachillerato Tecnológico No. 12');

-- Inventario unificado
INSERT INTO articulos (id, clave, nombre, categoria, subtipo, unidad, existencia_total, existencia_disponible, existencia_minima, ubicacion, descripcion) VALUES
 (1,  'R-001', 'Cloruro de sodio (NaCl) R.A.',      'reactivo',        'general',  'g',      500,  500,  100,  'Anaquel R-A1',       'Grado reactivo analítico'),
 (2,  'R-002', 'Ácido clorhídrico 37 %',             'reactivo',        'general',  'mL',     1000, 1000, 250,  'Gabinete de ácidos G-1', 'Corrosivo: manejar en campana'),
 (3,  'R-003', 'Hidróxido de sodio en lentejas',     'reactivo',        'general',  'g',      120,  120,  150,  'Anaquel R-B2',       'Por debajo del mínimo (genera alerta)'),
 (4,  'R-004', 'Etanol 96 %',                        'reactivo',        'general',  'mL',     2000, 2000, NULL, 'Gabinete de inflamables G-2', 'Usa la existencia mínima por defecto'),
 (5,  'C-001', 'Vaso de precipitado 250 mL',         'cristaleria',     'general',  'pieza',  30,   28,   10,   'Anaquel C-A1',       'Borosilicato'),
 (6,  'C-002', 'Matraz Erlenmeyer 250 mL',           'cristaleria',     'general',  'pieza',  20,   20,   8,    'Anaquel C-A2',       NULL),
 (7,  'C-003', 'Probeta graduada 100 mL',            'cristaleria',     'general',  'pieza',  15,   15,   5,    'Anaquel C-B1',       NULL),
 (8,  'C-004', 'Bureta de vidrio 50 mL',             'cristaleria',     'general',  'pieza',  1,    1,    0,    'Anaquel C-B2',       'Única pieza (sirve para probar el límite de 1 unidad)'),
 (9,  'B-001', 'Microscopio óptico compuesto',       'equipo_biologia', 'optico',   'pieza',  6,    6,    2,    'Laboratorio de Biología, gabinete B1', 'Controlado por horario'),
 (10, 'B-002', 'Estereoscopio binocular',            'equipo_biologia', 'optico',   'pieza',  1,    1,    0,    'Laboratorio de Biología, gabinete B2', 'Controlado por horario'),
 (11, 'B-003', 'Centrífuga clínica',                 'equipo_biologia', 'general',  'pieza',  2,    2,    0,    'Laboratorio de Biología, mesa 3',     NULL),
 (12, 'F-001', 'Osciloscopio digital 100 MHz',       'equipo_fisica',   'medicion', 'pieza',  1,    1,    0,    'Laboratorio de Física, gabinete F1',  'Controlado por horario'),
 (13, 'F-002', 'Multímetro digital',                 'equipo_fisica',   'medicion', 'pieza',  8,    8,    2,    'Laboratorio de Física, gabinete F2',  'Controlado por horario'),
 (14, 'F-003', 'Balanza analítica 0.1 mg',           'equipo_fisica',   'medicion', 'pieza',  2,    2,    0,    'Sala de balanzas',                    'Controlado por horario'),
 (15, 'F-004', 'Fuente de poder DC 0–30 V',          'equipo_fisica',   'general',  'pieza',  5,    5,    1,    'Laboratorio de Física, gabinete F3',  NULL);

-- Solicitudes de práctica (fechas relativas a hoy para que siempre sean futuras)
INSERT INTO solicitudes_practica (id, docente_id, nombre_practica, asignatura, grupo, num_alumnos, laboratorio, fecha_practica, hora_inicio, hora_fin, estado, observaciones) VALUES
 (1, 4, 'Observación de células vegetales', 'Biología Celular', '3B', 24, 'Lab. Biología', date('now', 'localtime', '+3 days'), '10:00', '12:00', 'aprobada',  'Equipos por binas'),
 (2, 5, 'Comprobación de la Ley de Ohm',    'Electromagnetismo', '5A', 20, 'Lab. Física',   date('now', 'localtime', '+3 days'), '08:00', '10:00', 'pendiente', NULL);

INSERT INTO detalle_solicitud (solicitud_id, articulo_id, cantidad) VALUES
 (1, 9, 4),     -- 4 microscopios
 (2, 13, 4),    -- 4 multímetros
 (2, 12, 1);    -- 1 osciloscopio

-- Préstamo histórico de Luis: devolvió 1 probeta dañada -> adeudo activo (queda bloqueado).
INSERT INTO prestamos (id, usuario_id, fecha_entrega, fecha_uso, fecha_limite, estado, entregado_por, recibido_por, fecha_cierre) VALUES
 (1, 2, datetime('now', 'localtime', '-10 days'), date('now', 'localtime', '-10 days'), date('now', 'localtime', '-9 days'),
  'devuelto_con_incidencias', 'Almacenista de turno', 'Almacenista de turno', datetime('now', 'localtime', '-9 days'));
INSERT INTO detalle_prestamo (id, prestamo_id, articulo_id, cantidad, cant_bueno, cant_danado, condicion, fecha_devolucion, observaciones) VALUES
 (1, 1, 7, 2, 1, 1, 'Mixta', datetime('now', 'localtime', '-9 days'), 'Una probeta con la base estrellada');
INSERT INTO adeudos (usuario_id, prestamo_id, detalle_id, articulo_id, cantidad, motivo, descripcion, creado_en) VALUES
 (2, 1, 1, 7, 1, 'Dañado', 'Probeta graduada 100 mL con la base estrellada', datetime('now', 'localtime', '-9 days'));

-- Préstamo activo de Ana: 2 vasos de precipitado (por eso C-001 tiene 28 disponibles de 30).
INSERT INTO prestamos (id, usuario_id, fecha_uso, fecha_limite, estado, entregado_por) VALUES
 (2, 1, date('now', 'localtime'), date('now', 'localtime', '+1 day'), 'activo', 'Almacenista de turno');
INSERT INTO detalle_prestamo (prestamo_id, articulo_id, cantidad, condicion) VALUES
 (2, 5, 2, 'Pendiente');
