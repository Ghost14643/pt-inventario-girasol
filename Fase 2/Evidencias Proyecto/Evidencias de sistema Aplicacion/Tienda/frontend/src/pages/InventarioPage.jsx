import React from "react";
import {
  AlertTriangle,
  Archive,
  ArchiveRestore,
  Boxes,
  CircleDollarSign,
  ChevronDown,
  ChevronRight,
  PackageCheck,
  Pencil,
  Search,
  Tags,
  X,
} from "lucide-react";
import { AppLayout } from "../components/AppLayout.jsx";
import { brandService, inventoryService } from "../services/api.js";

const money = (value) =>
  new Intl.NumberFormat("es-CL", {
    style: "currency",
    currency: "CLP",
    maximumFractionDigits: 0,
  }).format(Number(value || 0));

export function InventarioPage({ session, ...props }) {
  const [expandedProducts, setExpandedProducts] = React.useState(new Set());
  const [search, setSearch] = React.useState("");
  const [brand, setBrand] = React.useState("");
  const [brands, setBrands] = React.useState([]);
  const [rows, setRows] = React.useState([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState("");
  const [feedback, setFeedback] = React.useState("");
  const [includeDisabled, setIncludeDisabled] = React.useState(false);
  const [pendingProduct, setPendingProduct] = React.useState(null);
  const [editingProduct, setEditingProduct] = React.useState(null);
  const [editedName, setEditedName] = React.useState("");
  const [nameError, setNameError] = React.useState("");
  const [savingName, setSavingName] = React.useState(false);
  const [editingCostProduct, setEditingCostProduct] = React.useState(null);
  const [editedCost, setEditedCost] = React.useState("");
  const [costError, setCostError] = React.useState("");
  const [savingCost, setSavingCost] = React.useState(false);
  const [reconcilingCosts, setReconcilingCosts] = React.useState(false);
  const [reconcileError, setReconcileError] = React.useState("");
  const [statusError, setStatusError] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const [summary, setSummary] = React.useState({
    prendas_registradas: 0,
    unidades_disponibles: 0,
    marcas: 0,
    stock_bajo: 0,
    umbral_stock_bajo: 5,
  });
  const isAdmin = Boolean(session?.is_admin);

  const products = React.useMemo(() => {
    const grouped = new Map();

    for (const row of rows) {
      let product = grouped.get(row.id_producto);

      if (!product) {
        product = { ...row, variantes: [], stockTotal: 0 };
        grouped.set(row.id_producto, product);
      }

      product.variantes.push(row);
      product.stockTotal += Number(row["Total Stock"] || 0);
    }

    return [...grouped.values()];
  }, [rows]);

  function toggleProduct(id) {
    setExpandedProducts((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  React.useEffect(() => {
    Promise.all([inventoryService.summary(), brandService.list()])
      .then(([stats, list]) => {
        setSummary(stats);
        setBrands(list);
      })
      .catch(() => setError("No pudimos cargar el resumen del inventario."));
  }, []);

  React.useEffect(() => {
    const timer = setTimeout(() => {
      setLoading(true);
      const request =
        isAdmin && includeDisabled
          ? inventoryService.listAdmin(search, brand)
          : inventoryService.list(search, brand);
      request
        .then((result) => {
          setRows(result);
          setError("");
        })
        .catch(requestError =>
          setError(requestError?.response?.data?.detail || "No pudimos conectar con el inventario."),
        )
        .finally(() => setLoading(false));
    }, 250);
    return () => clearTimeout(timer);
  }, [search, brand, isAdmin, includeDisabled]);

  async function changeStatus() {
    if (!pendingProduct) return;
    const active = !pendingProduct.activo;
    setSaving(true);
    setStatusError("");
    setFeedback("");
    try {
      await inventoryService.setActive(pendingProduct.id_producto, active);
      setPendingProduct(null);
      setFeedback(
        active
          ? `${pendingProduct.nombre} fue reactivado.`
          : `${pendingProduct.nombre} fue deshabilitado. Su stock e historial se conservaron.`,
      );
      setIncludeDisabled(!active);
      try {
        setSummary(await inventoryService.summary());
      } catch {
        setFeedback((message) => `${message} El resumen no pudo actualizarse.`);
      }
    } catch (requestError) {
      setStatusError(
        requestError?.response?.data?.detail || "No fue posible actualizar el producto.",
      );
    } finally {
      setSaving(false);
    }
  }

  async function saveProductName(event) {
    event.preventDefault();
    if (!editingProduct || savingName) return;
    const nombre = editedName.trim();
    if (!nombre) {
      setNameError("El nombre de la prenda es obligatorio.");
      return;
    }

    setSavingName(true);
    setNameError("");
    setFeedback("");
    try {
      const updated = await inventoryService.updateName(
        editingProduct.id_producto,
        nombre,
      );
      setRows((current) =>
        current.map((row) =>
          row.id_producto === updated.id_producto
            ? { ...row, Prenda: updated.nombre }
            : row,
        ),
      );
      setEditingProduct(null);
      setFeedback("Nombre de la prenda actualizado.");
    } catch (requestError) {
      setNameError(
        requestError?.response?.data?.detail ||
          "No fue posible actualizar el nombre.",
      );
    } finally {
      setSavingName(false);
    }
  }

  async function saveProductCost(event) {
    event.preventDefault();
    if (!editingCostProduct || savingCost) return;
    if (editedCost.trim() === "") {
      setCostError("Ingresa el costo unitario real de compra.");
      return;
    }
    const costo = Number(editedCost);
    if (!Number.isFinite(costo) || costo < 0) {
      setCostError("Ingresa un costo no negativo válido.");
      return;
    }

    setSavingCost(true);
    setCostError("");
    setFeedback("");
    try {
      await inventoryService.updateCost(editingCostProduct.id_producto, costo);
      setEditingCostProduct(null);
      setEditedCost("");
      setFeedback(
        `Costo de adquisición actualizado para ${editingCostProduct.nombre}. Ya puedes volver a intentar la venta a crédito.`,
      );
    } catch (requestError) {
      setCostError(
        requestError?.response?.data?.detail ||
          "No fue posible actualizar el costo de adquisición.",
      );
    } finally {
      setSavingCost(false);
    }
  }

  async function reconcileCostsFromInvoices() {
    if (reconcilingCosts) return;
    setReconcilingCosts(true);
    setReconcileError("");
    setFeedback("");
    try {
      const result = await inventoryService.reconcileCostsFromInvoices();
      const updated = result.productos_actualizados?.length || 0;
      const pending = result.pendientes_revision || 0;
      const ambiguous = result.coincidencias_ambiguas || 0;
      const reviewNote = ambiguous
        ? ` ${ambiguous} coincidencia(s) ambigua(s) no se modificaron.`
        : "";
      setFeedback(
        updated
          ? `Se completó el costo de ${updated} producto(s) desde facturas aprobadas. ${pending} queda(n) para revisión porque no hubo una coincidencia segura.${reviewNote}`
          : pending
            ? `No se completaron costos automáticamente. ${pending} producto(s) siguen para revisión porque no hubo una coincidencia segura.${reviewNote}`
            : "No hay costos de adquisición pendientes.",
      );
    } catch (requestError) {
      setReconcileError(
        requestError?.response?.data?.detail ||
          "No fue posible buscar costos en las facturas aprobadas.",
      );
    } finally {
      setReconcilingCosts(false);
    }
  }

  return (
    <AppLayout {...props} session={session} active="inventario" title="Inventario" eyebrow="Control de existencias">
      <section className="metric-grid">
        <Metric icon={<Boxes />} tone="yellow" label="Prendas registradas" value={summary.prendas_registradas} sub="productos diferentes" />
        <Metric icon={<PackageCheck />} tone="green" label="Unidades disponibles" value={summary.unidades_disponibles} sub="stock total" />
        <Metric icon={<Tags />} tone="blue" label="Marcas" value={summary.marcas} sub="registradas" />
        <Metric icon={<AlertTriangle />} tone="red" label="Stock bajo" value={summary.stock_bajo} sub={`hasta ${summary.umbral_stock_bajo} unidades`} />
      </section>

      <section className="data-panel">
        <div className="data-panel__top">
          <div>
            <h2>Listado de prendas</h2>
            <p>Consulta stock, precio y marca de cada producto.</p>
          </div>
          {isAdmin && (
            <button
              type="button"
              className="secondary-button"
              onClick={reconcileCostsFromInvoices}
              disabled={reconcilingCosts}
            >
              {reconcilingCosts
                ? "Buscando en facturas…"
                : "Completar costos desde facturas"}
            </button>
          )}
        </div>
        {isAdmin && (
          <p>
            Completa solo costos faltantes con la factura aprobada más reciente
            que coincida de forma segura. No modifica stock ni ventas.
          </p>
        )}
        {reconcileError && (
          <p className="login-error" role="alert">{reconcileError}</p>
        )}
        <div className="toolbar">
          <label className="search-field">
            <Search size={19} />
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Buscar por nombre o código de barra..."
            />
          </label>
          <select value={brand} onChange={event => setBrand(event.target.value)}>
            <option value="">Todas las marcas</option>
            {brands.map(item => <option value={item.nombre} key={item.id}>{item.nombre}</option>)}
          </select>
          {isAdmin && (
            <select
              aria-label="Filtrar productos deshabilitados"
              value={includeDisabled ? "all" : "active"}
              onChange={event => setIncludeDisabled(event.target.value === "all")}
            >
              <option value="active">Solo activos</option>
              <option value="all">Todos los productos</option>
            </select>
          )}
        </div>

        {error ? (
          <div className="empty-state">
            <AlertTriangle />
            <strong>{error}</strong>
            <span>Comprueba que el servidor local esté iniciado.</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Prenda</th><th>Código</th><th>Marca</th><th>Precio</th>
                  <th>Stock</th><th>Estado</th>{isAdmin && <th>Acción</th>}
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr><td colSpan={isAdmin ? 7 : 6} className="table-message">Cargando inventario…</td></tr>
                ) : rows.length ? (
                  products.map((product) => {
                    const expanded = expandedProducts.has(product.id_producto);
                    const stock = product.stockTotal;
                    const active = product.activo !== false;

                    return (
                      <React.Fragment key={product.id_producto}>
                        <tr>
                          <td>
                            <div className="product-cell">
                              <button
                                type="button"
                                className="inventory-expand"
                                aria-expanded={expanded}
                                aria-label={`${expanded ? "Ocultar" : "Mostrar"} variantes de ${product.Prenda}`}
                                onClick={() =>
                                  toggleProduct(product.id_producto)
                                }
                              >
                                {expanded ? (
                                  <ChevronDown size={16} />
                                ) : (
                                  <ChevronRight size={16} />
                                )}
                              </button>
                              <span>{String(product.Prenda || "P")[0]}</span>
                              <strong>{product.Prenda || "Sin nombre"}</strong>
                            </div>
                          </td>
                          <td className="mono">{product.codigo_base || "—"}</td>
                          <td>
                            <span className="category-pill">
                              {product.Marca || "Sin marca"}
                            </span>
                          </td>
                          <td>
                            <strong>{money(product.Precio)}</strong>
                          </td>
                          <td>{stock} un.</td>
                          <td>
                            <span
                              className={`status-pill ${!active || stock === 0 ? "out" : stock <= 5 ? "low" : "ok"}`}
                            >
                              {!active
                                ? "Deshabilitado"
                                : stock === 0
                                  ? "Agotado"
                                  : stock <= 5
                                    ? "Stock bajo"
                                    : "Disponible"}
                            </span>
                          </td>
                          {isAdmin && (
                            <td>
                              <div className="inventory-row-actions">
                                <button
                                  type="button"
                                  className="icon-button"
                                  title="Editar nombre"
                                  aria-label={`Editar nombre de ${product.Prenda}`}
                                  onClick={() => {
                                    setNameError("");
                                    setEditedName(product.Prenda || "");
                                    setEditingProduct({
                                      id_producto: product.id_producto,
                                      nombre: product.Prenda || "",
                                    });
                                  }}
                                >
                                  <Pencil size={16} />
                                </button>
                                <button
                                  type="button"
                                  className="icon-button"
                                  title="Editar costo de adquisición"
                                  aria-label={`Editar costo de adquisición de ${product.Prenda}`}
                                  onClick={() => {
                                    setCostError("");
                                    setEditedCost("");
                                    setEditingCostProduct({
                                      id_producto: product.id_producto,
                                      nombre: product.Prenda || "este producto",
                                    });
                                  }}
                                >
                                  <CircleDollarSign size={16} />
                                </button>
                                <button
                                  type="button"
                                  className="secondary-button"
                                  onClick={() => {
                                    setStatusError("");
                                    setPendingProduct({
                                      id_producto: product.id_producto,
                                      nombre: product.Prenda || "Este producto",
                                      activo: active,
                                    });
                                  }}
                                >
                                  {active ? (
                                    <Archive size={16} />
                                  ) : (
                                    <ArchiveRestore size={16} />
                                  )}
                                  {active ? "Deshabilitar" : "Reactivar"}
                                </button>
                              </div>
                            </td>
                          )}
                        </tr>

                        {expanded &&
                          product.variantes.map((variant) => {
                            const variantStock = Number(
                              variant["Total Stock"] || 0,
                            );

                            return (
                              <tr
                                className="inventory-variant-row"
                                key={variant.id}
                              >
                                <td className="inventory-variant-name">
                                  {variant.talla || "Sin talla"}
                                  {variant.color ? ` · ${variant.color}` : ""}
                                </td>
                                <td className="mono">
                                  {variant.barcode || "—"}
                                  {variant.codigo_proveedor && variant.codigo_proveedor !== variant.barcode && (
                                    <small className="invoice-provider-code">
                                      Prov.: {variant.codigo_proveedor}
                                    </small>
                                  )}
                                </td>
                                <td>{product.Marca || "Sin marca"}</td>
                                <td>{money(product.Precio)}</td>
                                <td>{variantStock} un.</td>
                                <td>
                                  <span
                                    className={`status-pill ${!active || variantStock === 0 ? "out" : variantStock <= 5 ? "low" : "ok"}`}
                                  >
                                    {!active
                                      ? "Deshabilitado"
                                      : variantStock === 0
                                        ? "Agotado"
                                        : variantStock <= 5
                                          ? "Stock bajo"
                                          : "Disponible"}
                                  </span>
                                </td>
                                {isAdmin && <td />}
                              </tr>
                            );
                          })}
                      </React.Fragment>
                    );
                  })
                ) : (
                  <tr><td colSpan={isAdmin ? 7 : 6} className="table-message">No encontramos prendas con esos filtros.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        )}
        <footer className="panel-footer">
          Mostrando <strong>{products.length}</strong> prendas
        </footer>
        {feedback && <p role="status">{feedback}</p>}
      </section>

      {pendingProduct && (
        <div className={`modal-backdrop ${props.dark ? "theme-dark" : ""}`}>
          <div className="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="inventory-status-title">
            <button className="dialog-close" type="button" onClick={() => setPendingProduct(null)} aria-label="Cerrar">
              <X />
            </button>
            <span className="confirm-dialog__icon">
              {pendingProduct.activo ? <Archive /> : <ArchiveRestore />}
            </span>
            <h2 id="inventory-status-title">
              {pendingProduct.activo ? "¿Deshabilitar producto?" : "¿Reactivar producto?"}
            </h2>
            <p>
              <strong>{pendingProduct.nombre}</strong>
              {pendingProduct.activo
                ? " dejará de estar disponible para nuevas ventas. Se conservarán el stock y el historial."
                : " volverá a estar disponible en inventario y ventas."}
            </p>
            {statusError && <p className="login-error" role="alert">{statusError}</p>}
            <div className="modal-actions">
              <button className="secondary-button" type="button" disabled={saving} onClick={() => setPendingProduct(null)}>
                Cancelar
              </button>
              <button className="primary-button" type="button" disabled={saving} onClick={changeStatus}>
                {saving ? "Guardando…" : pendingProduct.activo ? "Sí, deshabilitar" : "Sí, reactivar"}
              </button>
            </div>
          </div>
        </div>
      )}

      {editingProduct && (
        <div className={`modal-backdrop ${props.dark ? "theme-dark" : ""}`}>
          <form
            className="confirm-dialog inventory-name-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="inventory-name-title"
            onSubmit={saveProductName}
          >
            <button
              className="dialog-close"
              type="button"
              disabled={savingName}
              onClick={() => setEditingProduct(null)}
              aria-label="Cerrar"
            >
              <X />
            </button>
            <span className="confirm-dialog__icon"><Pencil /></span>
            <h2 id="inventory-name-title">Editar nombre de prenda</h2>
            <p>El cambio se aplicará a todas las variantes del producto.</p>
            <label className="inventory-name-dialog__field">
              Nombre
              <input
                autoFocus
                maxLength="100"
                value={editedName}
                onChange={(event) => setEditedName(event.target.value)}
                disabled={savingName}
              />
            </label>
            {nameError && <p className="login-error" role="alert">{nameError}</p>}
            <div className="modal-actions">
              <button
                className="secondary-button"
                type="button"
                disabled={savingName}
                onClick={() => setEditingProduct(null)}
              >
                Cancelar
              </button>
              <button className="primary-button" type="submit" disabled={savingName}>
                {savingName ? "Guardando…" : "Guardar nombre"}
              </button>
            </div>
          </form>
        </div>
      )}

      {editingCostProduct && (
        <div className={`modal-backdrop ${props.dark ? "theme-dark" : ""}`}>
          <form
            className="confirm-dialog inventory-name-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="inventory-cost-title"
            onSubmit={saveProductCost}
          >
            <button
              className="dialog-close"
              type="button"
              disabled={savingCost}
              onClick={() => setEditingCostProduct(null)}
              aria-label="Cerrar"
            >
              <X />
            </button>
            <span className="confirm-dialog__icon"><CircleDollarSign /></span>
            <h2 id="inventory-cost-title">Costo de adquisición</h2>
            <p>
              Ingresa el costo unitario real pagado al proveedor para{" "}
              <strong>{editingCostProduct.nombre}</strong>. Se aplicará a todas
              sus variantes. Usa el valor de la factura de compra, no el precio
              de venta.
            </p>
            <label className="inventory-name-dialog__field">
              Costo unitario (CLP)
              <input
                autoFocus
                type="number"
                min="0"
                step="0.01"
                value={editedCost}
                onChange={(event) => setEditedCost(event.target.value)}
                disabled={savingCost}
                required
              />
            </label>
            {costError && <p className="login-error" role="alert">{costError}</p>}
            <div className="modal-actions">
              <button
                className="secondary-button"
                type="button"
                disabled={savingCost}
                onClick={() => setEditingCostProduct(null)}
              >
                Cancelar
              </button>
              <button className="primary-button" type="submit" disabled={savingCost}>
                {savingCost ? "Guardando…" : "Guardar costo"}
              </button>
            </div>
          </form>
        </div>
      )}
    </AppLayout>
  );
}

function Metric({ icon, tone, label, value, sub }) {
  return (
    <article className="metric-card">
      <span className={`metric-card__icon ${tone}`}>{icon}</span>
      <div><small>{label}</small><strong>{value}</strong><em>{sub}</em></div>
    </article>
  );
}
