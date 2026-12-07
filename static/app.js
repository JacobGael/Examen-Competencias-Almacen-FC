/* =====================================================================
   Almacén de Ciencias – lógica de la interfaz (JavaScript sin librerías)

   La interfaz solo ayuda a capturar datos: TODAS las reglas de negocio se
   validan en el servidor (app.py). Por eso aquí no se bloquea, por
   ejemplo, pedir más unidades de las disponibles: el backend lo rechaza
   y la pantalla muestra el motivo.
   ===================================================================== */
"use strict";

// ---------------------------------------------------------------------
// Utilidades
// ---------------------------------------------------------------------
const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => [...raiz.querySelectorAll(sel)];

/** Escapa texto para insertarlo en HTML (evita inyección de código). */
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const num = (n) => Number(n).toLocaleString("es-MX", { maximumFractionDigits: 3 });
const hoyISO = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const sumarDias = (iso, d) => { const f = new Date(iso + "T12:00:00"); f.setDate(f.getDate() + d); return f.toISOString().slice(0, 10); };

const CATEGORIA = { reactivo: "Reactivo", cristaleria: "Cristalería", equipo_biologia: "Equipo de biología", equipo_fisica: "Equipo de física" };
const TIPO_USR = { estudiante: "Estudiante", docente: "Docente", externo: "Externo" };
const ESTADO_BADGE = {
  pendiente: "warn", aprobada: "info", atendida: "ok", rechazada: "bad", cancelada: "",
  activo: "info", devuelto: "ok", devuelto_con_incidencias: "bad", liquidado: "ok",
};
const badge = (texto, clase = ESTADO_BADGE[texto] ?? "") =>
  `<span class="badge ${clase}">${esc(String(texto).replaceAll("_", " "))}</span>`;

/** Cliente HTTP: convierte las respuestas de error del backend en excepciones. */
const API = {
  async req(metodo, url, cuerpo) {
    const opciones = { method: metodo, headers: { "Content-Type": "application/json" } };
    if (cuerpo !== undefined) opciones.body = JSON.stringify(cuerpo);
    let resp, datos = null;
    try {
      resp = await fetch(url, opciones);
      datos = await resp.json();
    } catch (e) {
      throw Object.assign(new Error("No hay conexión con el servidor."), { detalles: [] });
    }
    if (!resp.ok || datos?.ok === false) {
      throw Object.assign(new Error(datos?.error || `Error ${resp.status}`), { detalles: datos?.detalles || [] });
    }
    return datos;
  },
  get: (u) => API.req("GET", u),
  post: (u, b) => API.req("POST", u, b),
  put: (u, b) => API.req("PUT", u, b),
  patch: (u, b) => API.req("PATCH", u, b),
};

/** Bloque de alerta HTML (ok | warn | bad) con lista opcional de detalles. */
function alerta(tipo, titulo, detalles = []) {
  const lista = detalles.length ? `<ul>${detalles.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : "";
  return `<div class="alert ${tipo}"><strong>${esc(titulo)}</strong>${lista}</div>`;
}

/** Notificación flotante temporal. */
function toast(tipo, titulo, detalles = []) {
  const div = document.createElement("div");
  div.className = "toast";
  div.innerHTML = alerta(tipo, titulo, detalles);
  $("#toasts").appendChild(div);
  setTimeout(() => div.remove(), tipo === "bad" ? 9000 : 5000);
}

const mostrarError = (e, destino) => {
  toast("bad", e.message, e.detalles);
  if (destino) destino.innerHTML = alerta("bad", e.message, e.detalles);
};

const alertasHTML = (alertas = []) => alertas.length
  ? alerta("warn", "Alertas de existencia mínima", alertas.map((a) => a.mensaje)) : "";

// ---------------------------------------------------------------------
// Estado compartido (catálogos en memoria)
// ---------------------------------------------------------------------
const estado = { usuarios: [], articulos: [], parametros: [] };

async function cargarCatalogos() {
  const [u, a] = await Promise.all([API.get("/api/usuarios"), API.get("/api/articulos")]);
  estado.usuarios = u.usuarios;
  estado.articulos = a.articulos;
  llenarSelectUsuarios();
  llenarSelectArticulos();
}

function llenarSelectUsuarios() {
  const opcion = (u) => `<option value="${u.id}">${esc(u.nombre)} · ${TIPO_USR[u.tipo]} · ${esc(u.identificador)}${u.adeudos_activos ? " ⚠ adeudo" : ""}</option>`;
  const activos = estado.usuarios.filter((u) => u.activo);
  for (const sel of [$("#ent-usuario"), $("#est-usuario")]) {
    const previo = sel.value;
    sel.innerHTML = `<option value="">— Seleccione —</option>` + activos.map(opcion).join("");
    sel.value = previo;
  }
  const doc = $("#doc-docente"), previo = doc.value;
  doc.innerHTML = activos.filter((u) => u.tipo === "docente").map(opcion).join("");
  if (previo) doc.value = previo;
}

function llenarSelectArticulos() {
  const grupos = Object.entries(CATEGORIA).map(([cat, etiqueta]) => {
    const items = estado.articulos.filter((a) => a.categoria === cat).map((a) =>
      `<option value="${a.id}">${a.requiere_horario ? "⏱ " : ""}${esc(a.clave)} · ${esc(a.nombre)} (disp. ${num(a.existencia_disponible)} ${esc(a.unidad)})</option>`);
    return items.length ? `<optgroup label="${etiqueta}">${items.join("")}</optgroup>` : "";
  }).join("");
  for (const sel of [$("#ent-articulo"), $("#sol-articulo")]) {
    sel.innerHTML = `<option value="">— Artículo —</option>` + grupos;
  }
}

async function cargarKPIs() {
  try {
    const r = await API.get("/api/resumen");
    const k = [
      ["Artículos activos", r.articulos, ""],
      ["Bajo existencia mínima", r.alertas, r.alertas ? "warn" : ""],
      ["Préstamos activos", r.prestamos_activos, ""],
      ["Préstamos vencidos", r.prestamos_vencidos, r.prestamos_vencidos ? "bad" : ""],
      ["Adeudos activos", r.adeudos_activos, r.adeudos_activos ? "bad" : ""],
      ["Solicitudes pendientes", r.solicitudes_pendientes, r.solicitudes_pendientes ? "warn" : ""],
    ];
    $("#kpis").innerHTML = k.map(([l, v, c]) => `<div class="kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");
  } catch (e) { /* el resumen es informativo; no interrumpe */ }
}

/** Recarga todo lo que puede haber cambiado tras una operación. */
async function refrescarTodo() {
  await cargarCatalogos();
  await Promise.all([cargarKPIs(), cargarInventario(), cargarDevoluciones(), cargarSolicitudesAdmin(),
                     cargarHistorial(), cargarSolicitudesAprobadas(), cargarMisSolicitudes(),
                     cargarAdeudosActivos(), renderUsuarios()]);
}

// ---------------------------------------------------------------------
// Navegación entre perfiles y pestañas
// ---------------------------------------------------------------------
$$(".role-btn").forEach((b) => b.addEventListener("click", () => {
  $$(".role-btn").forEach((x) => x.classList.toggle("active", x === b));
  $$(".role-panel").forEach((p) => p.classList.toggle("active", p.id === `role-${b.dataset.role}`));
}));
$$(".subtabs").forEach((nav) => nav.addEventListener("click", (ev) => {
  const b = ev.target.closest(".subtab");
  if (!b) return;
  const panel = nav.closest(".role-panel");
  $$(".subtab", nav).forEach((x) => x.classList.toggle("active", x === b));
  $$(".view", panel).forEach((v) => v.classList.toggle("active", v.id === `view-${b.dataset.view}`));
}));

// ---------------------------------------------------------------------
// Lista de artículos reutilizable (entrega directa y solicitud docente)
// ---------------------------------------------------------------------
class ListaArticulos {
  constructor(prefijo) {
    this.sel = $(`#${prefijo}-articulo`);
    this.cant = $(`#${prefijo}-cantidad`);
    this.tbody = $(`#${prefijo}-lineas tbody`);
    this.lineas = new Map(); // articulo_id -> cantidad
    $(`#${prefijo}-agregar`).addEventListener("click", () => this.agregar());
    this.tbody.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-quitar]");
      if (b) { this.lineas.delete(Number(b.dataset.quitar)); this.render(); }
    });
    this.render();
  }
  agregar() {
    const id = Number(this.sel.value), cantidad = Number(this.cant.value);
    if (!id) return toast("warn", "Seleccione un artículo.");
    if (!(cantidad > 0)) return toast("warn", "La cantidad debe ser mayor que cero.");
    this.lineas.set(id, Math.round(((this.lineas.get(id) || 0) + cantidad) * 1000) / 1000);
    this.cant.value = 1;
    this.render();
  }
  render() {
    if (!this.lineas.size) {
      this.tbody.innerHTML = `<tr><td colspan="4" class="empty">Sin artículos agregados</td></tr>`;
      return;
    }
    this.tbody.innerHTML = [...this.lineas].map(([id, cantidad]) => {
      const a = estado.articulos.find((x) => x.id === id) || { nombre: `#${id}`, unidad: "", existencia_disponible: 0 };
      const excede = cantidad > a.existencia_disponible;
      return `<tr>
        <td>${a.requiere_horario ? "⏱ " : ""}${esc(a.nombre)}</td>
        <td class="num">${num(cantidad)} ${esc(a.unidad)}</td>
        <td class="num">${num(a.existencia_disponible)} ${excede ? badge("excede", "bad") : ""}</td>
        <td><button type="button" class="mini danger" data-quitar="${id}">Quitar</button></td></tr>`;
    }).join("");
  }
  valores() { return [...this.lineas].map(([articulo_id, cantidad]) => ({ articulo_id, cantidad })); }
  limpiar() { this.lineas.clear(); this.render(); }
}

// =====================================================================
// ALMACENISTA · Ventanilla de entrega
// =====================================================================
const listaEntrega = new ListaArticulos("ent");
$("#ent-fecha").value = hoyISO();

$$('input[name="modo-entrega"]').forEach((r) => r.addEventListener("change", () => {
  const porSolicitud = $('input[name="modo-entrega"]:checked').value === "solicitud";
  $("#entrega-directo").hidden = porSolicitud;
  $("#entrega-solicitud").hidden = !porSolicitud;
}));

/** Muestra si la persona seleccionada puede recibir préstamos. */
async function mostrarEstadoEnVentanilla() {
  const id = $("#ent-usuario").value, caja = $("#ent-estado-usuario");
  if (!id) { caja.innerHTML = ""; return; }
  try {
    const r = await API.get(`/api/usuarios/${id}/estado`);
    caja.innerHTML = r.puede_recibir_prestamo
      ? alerta("ok", "Habilitado para préstamo", r.avisos)
      : alerta("bad", "Préstamo bloqueado", [...r.motivos, ...r.adeudos.map((a) =>
          `Adeudo #${a.id}: ${num(a.cantidad)} ${a.unidad} de ${a.articulo} (${a.motivo})`)]);
  } catch (e) { mostrarError(e, caja); }
}
$("#ent-usuario").addEventListener("change", mostrarEstadoEnVentanilla);

async function cargarSolicitudesAprobadas() {
  const r = await API.get("/api/solicitudes?estado=aprobada");
  const sel = $("#ent-solicitud");
  sel.innerHTML = r.solicitudes.length
    ? `<option value="">— Seleccione —</option>` + r.solicitudes.map((s) =>
        `<option value="${s.id}">#${s.id} · ${s.fecha_practica} ${s.hora_inicio}–${s.hora_fin} · ${esc(s.docente)} · ${esc(s.nombre_practica)}</option>`).join("")
    : `<option value="">No hay solicitudes aprobadas</option>`;
  sel._datos = r.solicitudes;
  $("#ent-solicitud-detalle").innerHTML = "";
}
$("#ent-solicitud").addEventListener("change", (ev) => {
  const s = (ev.target._datos || []).find((x) => x.id === Number(ev.target.value));
  $("#ent-solicitud-detalle").innerHTML = s ? alerta("ok", `${s.nombre_practica} · ${s.asignatura} ${s.grupo || ""}`,
    s.articulos.map((a) => `${num(a.cantidad)} ${a.unidad} · ${a.nombre}`)) : "";
});

$("#form-entrega").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const porSolicitud = $('input[name="modo-entrega"]:checked').value === "solicitud";
  const cuerpo = { entregado_por: $("#ent-almacenista").value, observaciones: $("#ent-obs").value };
  if (porSolicitud) {
    cuerpo.solicitud_id = $("#ent-solicitud").value;
  } else {
    Object.assign(cuerpo, {
      usuario_id: $("#ent-usuario").value, articulos: listaEntrega.valores(),
      fecha_uso: $("#ent-fecha").value, hora_inicio: $("#ent-hi").value, hora_fin: $("#ent-hf").value,
    });
  }
  const destino = $("#ent-resultado");
  try {
    const r = await API.post("/api/prestamos", cuerpo);
    const p = r.prestamo;
    destino.innerHTML = alerta("ok", r.mensaje) + alertasHTML(r.alertas) + `
      <div class="ticket">
        <dl>
          <dt>Préstamo</dt><dd>#${p.id} ${badge(p.estado)}</dd>
          <dt>Prestatario</dt><dd>${esc(p.usuario)} (${TIPO_USR[p.tipo_usuario]}, ${esc(p.identificador)})</dd>
          <dt>Uso</dt><dd>${p.fecha_uso} ${p.hora_inicio ? `${p.hora_inicio}–${p.hora_fin}` : ""}</dd>
          <dt>Devolver a más tardar</dt><dd><strong>${p.fecha_limite}</strong></dd>
        </dl>
        <table class="table compact"><thead><tr><th>Artículo</th><th class="num">Cant.</th><th>Condición</th></tr></thead><tbody>
          ${p.detalle.map((d) => `<tr><td>${esc(d.articulo)}</td><td class="num">${num(d.cantidad)} ${esc(d.unidad)}</td><td>${badge(d.condicion)}</td></tr>`).join("")}
        </tbody></table>
      </div>`;
    toast("ok", r.mensaje);
    r.alertas.forEach((a) => toast("warn", a.mensaje));
    listaEntrega.limpiar();
    $("#ent-obs").value = "";
    await refrescarTodo();
    mostrarEstadoEnVentanilla();
  } catch (e) { mostrarError(e, destino); }
});

// =====================================================================
// ALMACENISTA · Recepción de devoluciones
// =====================================================================
let prestamosActivos = [];

async function cargarDevoluciones() {
  const r = await API.get("/api/prestamos?estado=activo");
  prestamosActivos = r.prestamos;
  renderDevoluciones();
}

function renderDevoluciones() {
  const q = $("#dev-buscar").value.trim().toLowerCase();
  const filas = prestamosActivos.filter((p) => !q || `${p.id} ${p.usuario} ${p.identificador}`.toLowerCase().includes(q));
  $("#dev-lista tbody").innerHTML = filas.length ? filas.map((p) => `
    <tr data-id="${p.id}">
      <td>#${p.id}</td>
      <td>${esc(p.usuario)}<br><small class="muted">${esc(p.identificador)}</small></td>
      <td>${p.fecha_uso}${p.hora_inicio ? `<br><small class="muted">${p.hora_inicio}–${p.hora_fin}</small>` : ""}</td>
      <td>${p.fecha_limite} ${p.vencido ? badge("vencido", "bad") : ""}</td>
      <td><button class="mini" data-abrir="${p.id}">Recibir</button></td>
    </tr>`).join("") : `<tr><td colspan="5" class="empty">No hay préstamos activos</td></tr>`;
}
$("#dev-buscar").addEventListener("input", renderDevoluciones);
$("#dev-lista").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-abrir]");
  if (b) abrirDevolucion(Number(b.dataset.abrir));
});

function abrirDevolucion(id) {
  const p = prestamosActivos.find((x) => x.id === id);
  if (!p) return;
  $$("#dev-lista tr").forEach((tr) => tr.classList.toggle("selected", Number(tr.dataset.id) === id));
  const renglones = p.detalle.filter((d) => d.pendiente > 0);
  $("#dev-detalle").classList.remove("muted");
  $("#dev-detalle").innerHTML = `
    <p><strong>Préstamo #${p.id}</strong> · ${esc(p.usuario)} ${p.vencido ? badge("vencido", "bad") : ""}</p>
    <p class="hint">Indique cuántas piezas regresan en cada condición. Dañado o Faltante genera un adeudo automático
       y bloquea nuevos préstamos de la persona.</p>
    <form id="form-devolucion">
      <div class="table-wrap"><table class="table compact">
        <thead><tr><th>Artículo</th><th class="num">Pendiente</th><th>Bueno</th><th>Dañado</th><th>Faltante</th><th>Nota</th></tr></thead>
        <tbody>${renglones.map((d) => `
          <tr data-detalle="${d.id}" data-pendiente="${d.pendiente}">
            <td>${esc(d.articulo)}</td>
            <td class="num">${num(d.pendiente)}</td>
            <td><input type="number" min="0" step="1" name="bueno" value="${d.pendiente}"></td>
            <td><input type="number" min="0" step="1" name="danado" value="0"></td>
            <td><input type="number" min="0" step="1" name="faltante" value="0"></td>
            <td><input name="observaciones" placeholder="Opcional" style="width:130px"></td>
          </tr>`).join("")}
        </tbody></table></div>
      <div class="row-2" style="margin-top:.75rem">
        <label>Recibido por <input id="dev-recibe" value="Almacenista de turno"></label>
        <label>Observaciones <input id="dev-obs"></label>
      </div>
      <button type="submit" class="primary">Registrar devolución</button>
    </form>
    <div id="dev-resultado" style="margin-top:1rem"></div>`;

  $("#form-devolucion").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const filas = $$("#form-devolucion tbody tr").map((tr) => ({
      detalle_id: Number(tr.dataset.detalle),
      bueno: Number($('[name="bueno"]', tr).value || 0),
      danado: Number($('[name="danado"]', tr).value || 0),
      faltante: Number($('[name="faltante"]', tr).value || 0),
      observaciones: $('[name="observaciones"]', tr).value,
    }));
    try {
      const r = await API.post(`/api/prestamos/${p.id}/devolucion`,
        { renglones: filas, recibido_por: $("#dev-recibe").value, observaciones: $("#dev-obs").value });
      const html = alerta(r.adeudos_generados.length ? "warn" : "ok", r.mensaje,
        r.adeudos_generados.map((a) => `Adeudo #${a.id}: ${num(a.cantidad)} × ${a.articulo} (${a.motivo})`)) + alertasHTML(r.alertas);
      toast(r.adeudos_generados.length ? "warn" : "ok", r.mensaje);
      await refrescarTodo();
      $("#dev-detalle").innerHTML = html;
    } catch (e) { mostrarError(e, $("#dev-resultado")); }
  });
}

// =====================================================================
// ALMACENISTA · Verificación de estado y adeudos
// =====================================================================
$("#est-usuario").addEventListener("change", verificarEstado);

async function verificarEstado() {
  const id = $("#est-usuario").value, destino = $("#est-resultado");
  if (!id) { destino.innerHTML = "Seleccione a una persona."; return; }
  try {
    const r = await API.get(`/api/usuarios/${id}/estado`);
    const u = r.usuario;
    destino.classList.remove("muted");
    destino.innerHTML =
      (r.puede_recibir_prestamo ? alerta("ok", "Puede recibir préstamos", r.avisos) : alerta("bad", "No puede recibir préstamos", r.motivos)) +
      (r.puede_recibir_prestamo ? "" : (r.avisos.length ? alerta("warn", "Avisos", r.avisos) : "")) + `
      <div class="ticket"><dl>
        <dt>Nombre</dt><dd>${esc(u.nombre)}</dd>
        <dt>Tipo</dt><dd>${TIPO_USR[u.tipo]}</dd>
        <dt>Identificador</dt><dd>${esc(u.identificador)}</dd>
        ${u.tipo === "externo" ? `<dt>Responsable</dt><dd>${esc(u.responsable_academico)}</dd><dt>Institución</dt><dd>${esc(u.institucion_procedencia)}</dd>` : ""}
      </dl></div>
      <h3 style="font-size:.95rem;margin:.5rem 0">Préstamos activos (${r.prestamos_activos.length})</h3>
      ${r.prestamos_activos.length ? `<table class="table compact"><tbody>${r.prestamos_activos.map((p) =>
        `<tr><td>#${p.id}</td><td>${p.detalle.map((d) => `${num(d.pendiente)} × ${esc(d.articulo)}`).join("<br>")}</td>
         <td>límite ${p.fecha_limite} ${p.vencido ? badge("vencido", "bad") : ""}</td></tr>`).join("")}</tbody></table>` : `<p class="muted">Ninguno.</p>`}`;
  } catch (e) { mostrarError(e, destino); }
}

async function cargarAdeudosActivos() {
  const r = await API.get("/api/adeudos?estado=activo");
  $("#est-adeudos").innerHTML = r.adeudos.length ? `
    <div class="table-wrap"><table class="table">
      <thead><tr><th>#</th><th>Persona</th><th>Artículo</th><th>Motivo</th><th>Liquidar</th></tr></thead>
      <tbody>${r.adeudos.map((a) => `
        <tr>
          <td>#${a.id}</td>
          <td>${esc(a.usuario)}<br><small class="muted">${esc(a.identificador)}</small></td>
          <td>${num(a.cantidad)} ${esc(a.unidad)} · ${esc(a.articulo)}<br><small class="muted">${esc(a.descripcion || "")}</small></td>
          <td>${badge(a.motivo, "bad")}</td>
          <td>
            <select data-forma="${a.id}" style="min-width:130px">
              <option value="reposicion">Reposición</option><option value="pago">Pago</option><option value="condonacion">Condonación</option>
            </select>
            <button class="mini ok" data-liquidar="${a.id}" style="margin-top:.3rem">Liquidar</button>
          </td>
        </tr>`).join("")}</tbody></table></div>`
    : `<p class="muted">No hay adeudos activos.</p>`;
}
$("#est-adeudos").addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-liquidar]");
  if (!b) return;
  const id = b.dataset.liquidar, forma = $(`[data-forma="${id}"]`).value;
  const notas = prompt(`Notas para liquidar el adeudo #${id} (${forma}):`, "");
  if (notas === null) return;
  try {
    const r = await API.post(`/api/adeudos/${id}/liquidar`, { forma, notas });
    toast("ok", r.mensaje);
    await refrescarTodo();
    verificarEstado();
  } catch (e) { mostrarError(e); }
});

// =====================================================================
// ALMACENISTA · Prestatarios (M2)
// =====================================================================
function ajustarFormularioUsuario() {
  const externo = $("#usr-tipo").value === "externo";
  $("#usr-externo").hidden = !externo;
  $("#usr-adscripcion-lbl").hidden = externo;
}
$("#usr-tipo").addEventListener("change", ajustarFormularioUsuario);

function limpiarFormularioUsuario() {
  $("#form-usuario").reset();
  $("#usr-id").value = "";
  $("#usr-titulo").textContent = "Registrar prestatario";
  ajustarFormularioUsuario();
}
$("#usr-cancelar").addEventListener("click", limpiarFormularioUsuario);

$("#form-usuario").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const id = $("#usr-id").value;
  const cuerpo = {
    tipo: $("#usr-tipo").value, nombre: $("#usr-nombre").value, identificador: $("#usr-identificador").value,
    correo: $("#usr-correo").value, telefono: $("#usr-telefono").value,
    carrera_o_departamento: $("#usr-adscripcion").value,
    responsable_academico: $("#usr-responsable").value, institucion_procedencia: $("#usr-institucion").value,
    activo: $("#usr-activo").checked,
  };
  try {
    const r = id ? await API.put(`/api/usuarios/${id}`, cuerpo) : await API.post("/api/usuarios", cuerpo);
    toast("ok", r.mensaje);
    limpiarFormularioUsuario();
    await refrescarTodo();
  } catch (e) { mostrarError(e); }
});

function renderUsuarios() {
  const q = $("#usr-buscar").value.trim().toLowerCase(), tipo = $("#usr-filtro-tipo").value;
  const filas = estado.usuarios.filter((u) => (!tipo || u.tipo === tipo) &&
    (!q || `${u.nombre} ${u.identificador}`.toLowerCase().includes(q)));
  $("#usr-tabla tbody").innerHTML = filas.length ? filas.map((u) => `
    <tr>
      <td>${esc(u.nombre)}${u.tipo === "externo" ? `<br><small class="muted">${esc(u.institucion_procedencia)} · resp. ${esc(u.responsable_academico)}</small>` : ""}</td>
      <td>${TIPO_USR[u.tipo]}</td>
      <td>${esc(u.identificador)}</td>
      <td>${!u.activo ? badge("inactivo") : u.adeudos_activos ? badge(`${u.adeudos_activos} adeudo(s)`, "bad") : badge("al corriente", "ok")}
          ${u.prestamos_activos ? badge(`${u.prestamos_activos} préstamo(s)`, "info") : ""}</td>
      <td><button class="mini" data-editar="${u.id}">Editar</button></td>
    </tr>`).join("") : `<tr><td colspan="5" class="empty">Sin resultados</td></tr>`;
}
$("#usr-buscar").addEventListener("input", renderUsuarios);
$("#usr-filtro-tipo").addEventListener("change", renderUsuarios);
$("#usr-tabla").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-editar]");
  if (!b) return;
  const u = estado.usuarios.find((x) => x.id === Number(b.dataset.editar));
  $("#usr-id").value = u.id;
  $("#usr-tipo").value = u.tipo;
  $("#usr-nombre").value = u.nombre;
  $("#usr-identificador").value = u.identificador;
  $("#usr-correo").value = u.correo || "";
  $("#usr-telefono").value = u.telefono || "";
  $("#usr-adscripcion").value = u.carrera_o_departamento || "";
  $("#usr-responsable").value = u.responsable_academico || "";
  $("#usr-institucion").value = u.institucion_procedencia || "";
  $("#usr-activo").checked = !!u.activo;
  $("#usr-titulo").textContent = `Editar prestatario #${u.id}`;
  ajustarFormularioUsuario();
  $("#usr-nombre").focus();
});

// =====================================================================
// ADMINISTRADORA · Inventario unificado (M1)
// =====================================================================
async function cargarInventario() {
  const params = new URLSearchParams();
  if ($("#inv-buscar").value.trim()) params.set("q", $("#inv-buscar").value.trim());
  if ($("#inv-categoria").value) params.set("categoria", $("#inv-categoria").value);
  if ($("#inv-solo-alertas").checked) params.set("alerta", "1");
  const [r, al] = await Promise.all([API.get(`/api/articulos?${params}`), API.get("/api/alertas")]);
  $("#inv-alertas").innerHTML = al.alertas.length
    ? alerta("warn", `${al.alertas.length} artículo(s) en o por debajo de su existencia mínima`, al.alertas.map((a) => a.mensaje)) : "";
  $("#inv-tabla tbody").innerHTML = r.articulos.length ? r.articulos.map((a) => `
    <tr class="${a.alerta_minimo ? "row-alert" : ""}">
      <td><strong>${esc(a.clave)}</strong></td>
      <td>${esc(a.nombre)} ${a.requiere_horario ? badge(a.subtipo === "optico" ? "⏱ óptico" : "⏱ medición", "info") : ""}</td>
      <td>${CATEGORIA[a.categoria]}</td>
      <td>${esc(a.ubicacion)}</td>
      <td class="num">${num(a.existencia_total)} ${esc(a.unidad)}</td>
      <td class="num">${num(a.existencia_disponible)} ${a.alerta_minimo ? badge("mínimo", "warn") : ""}</td>
      <td class="num">${num(a.en_uso)}</td>
      <td class="num">${num(a.minimo_efectivo)}${a.existencia_minima === null ? ' <small class="muted">(def.)</small>' : ""}</td>
      <td><button class="mini" data-editar-art="${a.id}">Editar</button></td>
    </tr>`).join("") : `<tr><td colspan="9" class="empty">Sin artículos</td></tr>`;
  $("#inv-tabla")._datos = r.articulos;
}
let temporizador;
$("#inv-buscar").addEventListener("input", () => { clearTimeout(temporizador); temporizador = setTimeout(cargarInventario, 250); });
$("#inv-categoria").addEventListener("change", cargarInventario);
$("#inv-solo-alertas").addEventListener("change", cargarInventario);

const dlg = $("#dlg-articulo");
function abrirArticulo(a = null) {
  $("#form-articulo").reset();
  $("#art-id").value = a?.id ?? "";
  $("#art-titulo").textContent = a ? `Editar ${a.clave}` : "Nuevo artículo";
  if (a) {
    $("#art-clave").value = a.clave; $("#art-nombre").value = a.nombre; $("#art-categoria").value = a.categoria;
    $("#art-subtipo").value = a.subtipo; $("#art-unidad").value = a.unidad; $("#art-total").value = a.existencia_total;
    $("#art-minima").value = a.existencia_minima ?? ""; $("#art-ubicacion").value = a.ubicacion;
    $("#art-descripcion").value = a.descripcion || ""; $("#art-activo").checked = !!a.activo;
    $("#art-nota").textContent = a.en_uso > 0
      ? `Hay ${num(a.en_uso)} unidad(es) prestadas: la existencia total no puede ser menor y la disponible se recalcula automáticamente.` : "";
  } else {
    $("#art-nota").textContent = "La existencia disponible inicial será igual a la existencia total.";
  }
  dlg.showModal();
}
$("#inv-nuevo").addEventListener("click", () => abrirArticulo());
$("#art-cerrar").addEventListener("click", () => dlg.close());
$("#inv-tabla").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-editar-art]");
  if (b) abrirArticulo($("#inv-tabla")._datos.find((a) => a.id === Number(b.dataset.editarArt)));
});
$("#form-articulo").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const id = $("#art-id").value;
  const cuerpo = {
    clave: $("#art-clave").value, nombre: $("#art-nombre").value, categoria: $("#art-categoria").value,
    subtipo: $("#art-subtipo").value, unidad: $("#art-unidad").value, existencia_total: $("#art-total").value,
    existencia_minima: $("#art-minima").value, ubicacion: $("#art-ubicacion").value,
    descripcion: $("#art-descripcion").value, activo: $("#art-activo").checked,
  };
  try {
    const r = id ? await API.put(`/api/articulos/${id}`, cuerpo) : await API.post("/api/articulos", cuerpo);
    toast("ok", r.mensaje);
    r.alertas.forEach((a) => toast("warn", a.mensaje));
    dlg.close();
    await refrescarTodo();
  } catch (e) { mostrarError(e); }
});

// =====================================================================
// ADMINISTRADORA · Solicitudes de práctica
// =====================================================================
const articulosSolicitud = (s) => s.articulos.map((a) => `${num(a.cantidad)} × ${esc(a.nombre)}`).join("<br>");

async function cargarSolicitudesAdmin() {
  const est = $("#sol-filtro-estado").value;
  const r = await API.get(`/api/solicitudes${est ? `?estado=${est}` : ""}`);
  $("#sol-tabla tbody").innerHTML = r.solicitudes.length ? r.solicitudes.map((s) => `
    <tr>
      <td>#${s.id}</td>
      <td>${s.fecha_practica}<br><small class="muted">${s.hora_inicio}–${s.hora_fin}</small></td>
      <td>${esc(s.docente)}</td>
      <td>${esc(s.nombre_practica)}<br><small class="muted">${esc(s.asignatura)} ${esc(s.grupo || "")} · ${s.num_alumnos} alumnos</small></td>
      <td>${articulosSolicitud(s)}</td>
      <td>${badge(s.estado)}${s.motivo_rechazo ? `<br><small class="muted">${esc(s.motivo_rechazo)}</small>` : ""}</td>
      <td>${s.estado === "pendiente" ? `<button class="mini ok" data-sol="${s.id}" data-estado="aprobada">Aprobar</button>
                                        <button class="mini danger" data-sol="${s.id}" data-estado="rechazada">Rechazar</button>` : ""}</td>
    </tr>`).join("") : `<tr><td colspan="7" class="empty">Sin solicitudes</td></tr>`;
}
$("#sol-filtro-estado").addEventListener("change", cargarSolicitudesAdmin);

/** Cambia el estado de una solicitud (aprobar, rechazar, cancelar). */
async function cambiarEstadoSolicitud(id, nuevo) {
  let motivo = "";
  if (nuevo === "rechazada") {
    motivo = prompt("Motivo del rechazo:");
    if (!motivo) return;
  } else if (nuevo === "cancelada" && !confirm(`¿Cancelar la solicitud #${id}?`)) {
    return;
  }
  try {
    const r = await API.patch(`/api/solicitudes/${id}/estado`, { estado: nuevo, motivo });
    toast("ok", r.mensaje);
    await refrescarTodo();
  } catch (e) { mostrarError(e); }
}
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-sol]");
  if (b) cambiarEstadoSolicitud(b.dataset.sol, b.dataset.estado);
});

// =====================================================================
// ADMINISTRADORA · Historial de préstamos y adeudos
// =====================================================================
async function cargarHistorial() {
  const est = $("#his-estado").value;
  const [p, a] = await Promise.all([API.get(`/api/prestamos${est ? `?estado=${est}` : ""}`), API.get("/api/adeudos")]);
  $("#his-prestamos tbody").innerHTML = p.prestamos.length ? p.prestamos.map((x) => `
    <tr><td>#${x.id}</td><td>${esc(x.usuario)}</td>
        <td>${x.detalle.map((d) => `${num(d.cantidad)} × ${esc(d.articulo)} ${badge(d.condicion)}`).join("<br>")}</td>
        <td>${x.fecha_limite} ${x.vencido ? badge("vencido", "bad") : ""}</td><td>${badge(x.estado)}</td></tr>`).join("")
    : `<tr><td colspan="5" class="empty">Sin préstamos</td></tr>`;
  $("#his-adeudos tbody").innerHTML = a.adeudos.length ? a.adeudos.map((x) => `
    <tr><td>#${x.id}</td><td>${esc(x.usuario)}</td><td>${num(x.cantidad)} × ${esc(x.articulo)}</td>
        <td>${badge(x.motivo, "bad")}</td>
        <td>${badge(x.estado)}${x.forma_liquidacion ? `<br><small class="muted">${x.forma_liquidacion}</small>` : ""}</td></tr>`).join("")
    : `<tr><td colspan="5" class="empty">Sin adeudos</td></tr>`;
}
$("#his-estado").addEventListener("change", cargarHistorial);

// =====================================================================
// ADMINISTRADORA · Parámetros
// =====================================================================
async function cargarParametros() {
  const r = await API.get("/api/parametros");
  estado.parametros = r.parametros;
  const control = (p) => {
    if (p.clave === "modo_traslape") {
      return `<select name="${p.clave}">${["estricto", "capacidad"].map((o) => `<option ${o === p.valor ? "selected" : ""}>${o}</option>`).join("")}</select>`;
    }
    const tipo = p.tipo === "hora" ? "time" : (p.tipo === "texto" ? "text" : "number");
    const paso = p.tipo === "entero" ? 'step="1" min="0"' : p.tipo === "decimal" ? 'step="any" min="0"' : "";
    return `<input type="${tipo}" name="${p.clave}" value="${esc(p.valor)}" ${paso}>`;
  };
  $("#form-parametros").innerHTML = r.parametros.map((p) => `
    <label><strong style="color:var(--ink)">${esc(p.clave)}</strong> — ${esc(p.descripcion)} ${control(p)}</label>`).join("") +
    `<button type="submit" class="primary">Guardar parámetros</button>`;
  // Diferencia mínima para solicitudes de práctica según el parámetro.
  const anticip = Number(r.parametros.find((p) => p.clave === "dias_anticipacion_practica")?.valor || 0);
  $("#sol-fecha").min = sumarDias(hoyISO(), anticip);
  if (!$("#sol-fecha").value) $("#sol-fecha").value = sumarDias(hoyISO(), Math.max(anticip, 1));
}
$("#form-parametros").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const cuerpo = {};
  for (const el of $$("[name]", ev.target)) {
    const original = estado.parametros.find((p) => p.clave === el.name);
    if (original && String(original.valor) !== el.value) cuerpo[el.name] = el.value;
  }
  if (!Object.keys(cuerpo).length) return toast("warn", "No hay cambios que guardar.");
  try {
    const r = await API.put("/api/parametros", cuerpo);
    toast("ok", r.mensaje);
    await cargarParametros();
    await refrescarTodo();
  } catch (e) { mostrarError(e); }
});

// =====================================================================
// DOCENTE · Solicitud de prácticas (M3)
// =====================================================================
const listaSolicitud = new ListaArticulos("sol");

$("#form-solicitud").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const cuerpo = {
    docente_id: $("#doc-docente").value, nombre_practica: $("#sol-nombre").value,
    asignatura: $("#sol-asignatura").value, grupo: $("#sol-grupo").value, num_alumnos: $("#sol-alumnos").value,
    laboratorio: $("#sol-laboratorio").value, fecha_practica: $("#sol-fecha").value,
    hora_inicio: $("#sol-hi").value, hora_fin: $("#sol-hf").value,
    observaciones: $("#sol-obs").value, articulos: listaSolicitud.valores(),
  };
  const destino = $("#sol-resultado");
  try {
    const r = await API.post("/api/solicitudes", cuerpo);
    const s = r.solicitud;
    destino.innerHTML = alerta("ok", r.mensaje, [
      `${s.nombre_practica} · ${s.fecha_practica} de ${s.hora_inicio} a ${s.hora_fin}`,
      ...s.articulos.map((a) => `${num(a.cantidad)} ${a.unidad} · ${a.nombre}`)]);
    toast("ok", r.mensaje);
    listaSolicitud.limpiar();
    $("#sol-nombre").value = ""; $("#sol-obs").value = "";
    await refrescarTodo();
  } catch (e) { mostrarError(e, destino); }
});

async function cargarMisSolicitudes() {
  const id = $("#doc-docente").value;
  if (!id) { $("#doc-tabla tbody").innerHTML = `<tr><td colspan="6" class="empty">No hay docentes registrados</td></tr>`; return; }
  const r = await API.get(`/api/solicitudes?docente_id=${id}`);
  $("#doc-tabla tbody").innerHTML = r.solicitudes.length ? r.solicitudes.map((s) => `
    <tr><td>#${s.id}</td><td>${s.fecha_practica}<br><small class="muted">${s.hora_inicio}–${s.hora_fin}</small></td>
        <td>${esc(s.nombre_practica)}<br><small class="muted">${esc(s.asignatura)}</small></td>
        <td>${articulosSolicitud(s)}</td>
        <td>${badge(s.estado)}${s.motivo_rechazo ? `<br><small class="muted">${esc(s.motivo_rechazo)}</small>` : ""}</td>
        <td>${["pendiente", "aprobada"].includes(s.estado) ? `<button class="mini danger" data-sol="${s.id}" data-estado="cancelada">Cancelar</button>` : ""}</td></tr>`).join("")
    : `<tr><td colspan="6" class="empty">Sin solicitudes</td></tr>`;
}
$("#doc-docente").addEventListener("change", cargarMisSolicitudes);

// ---------------------------------------------------------------------
// Arranque
// ---------------------------------------------------------------------
(async function iniciar() {
  try {
    await cargarParametros();
    await refrescarTodo();
  } catch (e) {
    mostrarError(e);
  }
})();
