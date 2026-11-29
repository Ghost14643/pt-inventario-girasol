import React from 'react';
import {
  Check,
  Copy,
  Eye,
  FileText,
  LoaderCircle,
  Plus,
  RefreshCw,
  Save,
  ScanLine,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { brandService, inventoryService, invoiceService } from '../services/api.js';

const pendingStatus = 'PENDIENTE_APROBACION';
const processingStatus = 'EN_PROCESO_APROBACION';
const extractionLabels = {
  XML_DTE: 'XML del DTE',
  PDF_TEXTO: 'Texto del PDF',
  TESSERACT: 'OCR Tesseract',
  REVISION_MANUAL: 'Revisión manual',
};

const createProductGroupId = () =>
  globalThis.crypto?.randomUUID?.() ||
  `producto-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

function errorMessage(error, fallback) {
  return error?.response?.data?.detail || fallback;
}

function inventoryProductLabel(product) {
  const variant = [product.talla, product.color].filter(Boolean).join(' · ');
  const details = [
    product.Marca,
    product.codigo_base,
    variant,
    `SKU ${product.barcode}`,
  ].filter(Boolean);
  return `${product.Prenda} · ${details.join(' · ')} · ${product['Total Stock'] || 0} un.`;
}

function toEditableItems(items = []) {
  const groups = new Map();
  return items.map((item, index) => {
    const codigoProveedor = item.codigo_proveedor || item.sku || '';
    const groupKey = `${codigoProveedor.trim().toLowerCase()}|${(item.nombre || '').trim().toLowerCase()}`;
    const grupoProducto = item.grupo_producto || (
      codigoProveedor
        ? groups.get(groupKey) || createProductGroupId()
        : createProductGroupId()
    );
    if (codigoProveedor && !groups.has(groupKey)) {
      groups.set(groupKey, grupoProducto);
    }

    return {
      ...item,
      sku: item.sku === codigoProveedor ? '' : item.sku || '',
      codigo_proveedor: codigoProveedor,
      codigo_base: item.codigo_base || '',
      grupo_producto: grupoProducto || `producto-${index}`,
      talla: item.talla || '',
      color: item.color || '',
      cantidad: String(item.cantidad),
      marca: item.marca || '',
      precio_costo: item.precio_costo == null ? '' : String(item.precio_costo),
      precio_venta: item.precio_venta == null ? '' : String(item.precio_venta),
    };
  });
}

export function InvoiceReceivingPanel() {
  const [file, setFile] = React.useState(null);
  const [invoices, setInvoices] = React.useState([]);
  const [catalogue, setCatalogue] = React.useState([]);
  const [brands, setBrands] = React.useState([]);
  const [selectedId, setSelectedId] = React.useState('');
  const [items, setItems] = React.useState([]);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState('');
  const [error, setError] = React.useState('');
  const [message, setMessage] = React.useState('');
  const [preview, setPreview] = React.useState(null);
  const [invoiceToDelete, setInvoiceToDelete] = React.useState(null);
  const [margin, setMargin] = React.useState('');
  const [identity, setIdentity] = React.useState({
    rut_emisor: '',
    tipo_dte: '',
    folio: '',
  });
  const fileInput = React.useRef(null);
  const selectedInvoice = invoices.find((invoice) => invoice.id === selectedId);
  const canEdit = selectedInvoice?.estado === pendingStatus;

  const loadPending = React.useCallback(async () => {
    const pending = await invoiceService.pending();
    setInvoices(pending);
    setSelectedId((current) =>
      pending.some((invoice) => invoice.id === current) ? current : '',
    );
    return pending;
  }, []);

  React.useEffect(() => {
    loadPending()
      .catch((cause) => setError(errorMessage(cause, 'No se pudieron cargar las facturas pendientes.')))
      .finally(() => setLoading(false));
  }, [loadPending]);

  React.useEffect(() => {
    inventoryService.list()
      .then(setCatalogue)
      .catch((cause) => setError(errorMessage(cause, 'No se pudo cargar el catálogo para vincular los SKU.')));
    brandService.list()
      .then(setBrands)
      .catch((cause) => setError(errorMessage(cause, 'No se pudieron cargar las marcas.')));
  }, []);

  React.useEffect(() => {
    setItems(toEditableItems(selectedInvoice?.items));
    setIdentity({
      rut_emisor: selectedInvoice?.rut_emisor || '',
      tipo_dte: selectedInvoice?.tipo_dte ? String(selectedInvoice.tipo_dte) : '',
      folio: selectedInvoice?.folio || '',
    });
  }, [
    selectedInvoice?.id,
    selectedInvoice?.fecha_actualizacion,
    selectedInvoice?.estado,
    selectedInvoice?.rut_emisor,
    selectedInvoice?.tipo_dte,
    selectedInvoice?.folio,
  ]);

  React.useEffect(() => {
    if (!preview) return undefined;
    return () => URL.revokeObjectURL(preview.url);
  }, [preview]);

  async function refresh() {
    setError('');
    try {
      await loadPending();
    } catch (cause) {
      setError(errorMessage(cause, 'No se pudieron cargar las facturas pendientes.'));
    }
  }

  async function scanInvoice() {
    if (!file) {
      setError('Selecciona un XML, PDF o imagen primero.');
      return;
    }
    setBusy('scan');
    setError('');
    setMessage('');
    try {
      const invoice = await invoiceService.scan(file);
      setInvoices((current) => [invoice, ...current.filter((item) => item.id !== invoice.id)]);
      setSelectedId(invoice.id);
      setFile(null);
      if (fileInput.current) fileInput.current.value = '';
      setMessage('Factura procesada. Revisa los productos y confirma RUT emisor, tipo DTE y folio antes de aprobar.');
    } catch (cause) {
      setError(errorMessage(cause, 'No se pudo escanear la factura.'));
    } finally {
      setBusy('');
    }
  }

  function changeItem(index, key, value) {
    setItems((current) =>
      current.map((item, itemIndex) =>
        itemIndex === index ? { ...item, [key]: value } : item,
      ),
    );
  }

  function selectInventorySku(index, value) {
    const product = catalogue.find((row) =>
      String(row.barcode || row.sku || '').trim().toLowerCase() === value.trim().toLowerCase(),
    );
    setItems((current) => {
      const group = current[index]?.grupo_producto;
      return current.map((item, itemIndex) => {
        if (itemIndex !== index && item.grupo_producto !== group) return item;
        if (!value || !product) {
          return itemIndex === index ? { ...item, sku: '' } : item;
        }
        const sharedProduct = {
          ...item,
          codigo_base: product.codigo_base || item.codigo_base,
          nombre: product.Prenda || item.nombre,
          marca: product.Marca === 'Sin marca' ? item.marca : product.Marca || item.marca,
        };
        if (itemIndex !== index) return sharedProduct;
        return {
          ...sharedProduct,
          sku: product.barcode || product.sku,
          talla: product.talla || item.talla,
          color: product.color || item.color,
          precio_venta: String(Number(product.Precio || 0)),
        };
      });
    });
  }

  function selectProductBase(index, value) {
    const product = catalogue.find((row) =>
      String(row.codigo_base || '').trim().toLowerCase() === value.trim().toLowerCase(),
    );
    setItems((current) => {
      const group = current[index]?.grupo_producto;
      return current.map((item, itemIndex) => {
        if (itemIndex !== index && item.grupo_producto !== group) return item;
        if (!product) return { ...item, codigo_base: value, sku: '' };
        return {
          ...item,
          codigo_base: value,
          sku: '',
          nombre: product.Prenda || item.nombre,
          marca: product.Marca || item.marca,
        };
      });
    });
  }

  function isExistingSku(value) {
    const sku = value.trim().toLowerCase();
    if (!sku) return false;
    return catalogue.some((product) =>
      String(product.barcode || product.sku || '').trim().toLowerCase() === sku,
    );
  }

  function addVariant(index) {
    setItems((current) => {
      const source = current[index];
      if (!source) return current;
      return [...current, {
        ...source,
        sku: '',
        talla: '',
        color: '',
        cantidad: '1',
      }];
    });
  }

  function validatedItems() {
    if (!items.length) {
      setError('Agrega al menos un producto a la factura.');
      return null;
    }
    const cleanItems = items.map((item) => ({
      sku: item.sku.trim(),
      codigo_proveedor: item.codigo_proveedor.trim(),
      codigo_base: item.codigo_base.trim(),
      nombre: item.nombre.trim(),
      marca: item.marca.trim(),
      grupo_producto: item.grupo_producto,
      talla: item.talla.trim(),
      color: item.color.trim(),
      cantidad: Number(item.cantidad),
      precio_costo: item.precio_costo === '' ? null : Number(item.precio_costo),
      precio_venta: item.precio_venta === '' ? null : Number(item.precio_venta),
    }));
    if (cleanItems.some((item) =>
      (!item.sku && !item.codigo_proveedor && !item.codigo_base)
      || !Number.isInteger(item.cantidad)
      || item.cantidad < 1
      || (!isExistingSku(item.sku) && (!item.nombre || !item.marca))
      || item.precio_venta == null
      || !Number.isFinite(item.precio_venta)
      || item.precio_venta < 0
      || (item.precio_costo != null && (!Number.isFinite(item.precio_costo) || item.precio_costo < 0))
    )) {
      setError('Completa el SKU, la cantidad y el precio de venta; para un producto nuevo indica también nombre y marca.');
      return null;
    }
    return cleanItems;
  }

  function applyMargin() {
    const percentage = Number(margin);
    if (!Number.isFinite(percentage) || percentage < 0) {
      setError('Ingresa un margen porcentual válido.');
      return;
    }
    const withoutCost = items.some((item) => item.precio_costo === '');
    setItems((current) => current.map((item) => {
      const cost = Number(item.precio_costo);
      if (!Number.isFinite(cost) || cost < 0) return item;
      return { ...item, precio_venta: String(Math.round(cost * (1 + percentage / 100))) };
    }));
    setError(withoutCost ? 'Se calcularon los precios de las líneas con costo; completa manualmente las que no tienen costo.' : '');
    setMessage('');
  }

  async function saveItems() {
    if (!selectedInvoice || !canEdit) return;
    const identityValues = [
      identity.rut_emisor.trim(),
      identity.tipo_dte.trim(),
      identity.folio.trim(),
    ];
    if (identityValues.some(Boolean) && identityValues.some((value) => !value)) {
      setError('Completa los tres datos de identificación DTE o déjalos vacíos.');
      return;
    }
    const cleanItems = validatedItems();
    if (!cleanItems) return;
    setBusy('save');
    setError('');
    setMessage('');
    try {
      const updated = await invoiceService.saveItems(selectedInvoice.id, cleanItems, identity);
      setInvoices((current) => current.map((invoice) => invoice.id === updated.id ? updated : invoice));
      setMessage('Líneas guardadas correctamente.');
    } catch (cause) {
      setError(errorMessage(cause, 'No se pudieron guardar los productos de la factura.'));
    } finally {
      setBusy('');
    }
  }

  async function openInvoicePreview() {
    if (!selectedInvoice) return;
    setBusy('preview');
    setError('');
    try {
      const fileContent = await invoiceService.file(selectedInvoice.id);
      setPreview({
        url: URL.createObjectURL(fileContent),
        contentType: selectedInvoice.content_type,
        filename: selectedInvoice.nombre_archivo,
        text: selectedInvoice.content_type.includes('xml') ? await fileContent.text() : '',
      });
    } catch (cause) {
      setError(errorMessage(cause, 'No se pudo abrir el archivo de la factura.'));
    } finally {
      setBusy('');
    }
  }

  async function approveInvoice() {
    if (!selectedInvoice) return;
    setError('');
    setMessage('');
    if (canEdit) {
      if (!identity.rut_emisor.trim() || !identity.tipo_dte.trim() || !identity.folio.trim()) {
        setError('Completa el RUT emisor, tipo DTE y folio antes de aprobar la factura.');
        return;
      }
      const cleanItems = validatedItems();
      if (!cleanItems) return;
      setBusy('approve');
      try {
        const updated = await invoiceService.saveItems(selectedInvoice.id, cleanItems, identity);
        setInvoices((current) => current.map((invoice) => invoice.id === updated.id ? updated : invoice));
      } catch (cause) {
        setError(errorMessage(cause, 'No se pudieron guardar los productos de la factura.'));
        setBusy('');
        return;
      }
    } else {
      setBusy('approve');
    }

    try {
      await invoiceService.approve(selectedInvoice.id);
      setInvoices((current) => current.filter((invoice) => invoice.id !== selectedInvoice.id));
      setSelectedId('');
      setItems([]);
      setMessage('Factura aprobada y stock ingresado al inventario.');
    } catch (cause) {
      const approvalError = errorMessage(cause, 'No se pudo aprobar la factura.');
      setError(approvalError);
      try {
        await loadPending();
      } catch (refreshError) {
        setError(`${approvalError} ${errorMessage(refreshError, 'No se pudo actualizar la lista de facturas.')}`);
      }
    } finally {
      setBusy('');
    }
  }

  async function deleteInvoice() {
    if (!invoiceToDelete || busy) return;
    const invoice = invoiceToDelete;
    setBusy('delete');
    setError('');
    setMessage('');
    try {
      await invoiceService.remove(invoice.id);
      setInvoices((current) => current.filter((item) => item.id !== invoice.id));
      setSelectedId((current) => current === invoice.id ? '' : current);
      setInvoiceToDelete(null);
      setPreview(null);
      setMessage('Factura pendiente eliminada.');
    } catch (cause) {
      setError(errorMessage(cause, 'No se pudo eliminar la factura.'));
    } finally {
      setBusy('');
    }
  }

  return (
    <section className="invoice-workspace">
      <section className="data-panel invoice-upload">
        <div className="form-heading">
          <span><ScanLine /></span>
          <div>
            <h2>Escanear factura</h2>
            <p>Sube el XML del DTE; si no lo tienes, prueba con PDF o imagen. La extracción se ejecuta localmente.</p>
          </div>
        </div>
        <div className="invoice-upload__controls">
          <label className="invoice-file">
            <FileText size={20} />
            <span>{file?.name || 'Seleccionar XML, PDF o imagen (máximo 15 MB)'}</span>
            <input
              ref={fileInput}
              type="file"
              accept="application/xml,text/xml,application/pdf,image/jpeg,image/png,image/webp,.xml,.pdf,.jpg,.jpeg,.png,.webp"
              onChange={(event) => setFile(event.target.files?.[0] || null)}
            />
          </label>
          <button
            className="primary-button"
            type="button"
            disabled={!file || Boolean(busy)}
            onClick={scanInvoice}
          >
            {busy === 'scan' ? <LoaderCircle className="invoice-spin" /> : <Upload />}
            {busy === 'scan' ? 'Procesando…' : 'Subir factura'}
          </button>
        </div>
        <p className="invoice-note">La extracción propone los productos; valida los datos. En PDF o imagen, completa manualmente RUT emisor, tipo DTE y folio antes de aprobar.</p>
      </section>

      <div className="invoice-columns">
        <aside className="data-panel invoice-pending">
          <div className="invoice-section-heading">
            <div>
              <h2>Facturas por revisar</h2>
              <p>{invoices.length} pendientes</p>
            </div>
            <button
              className="icon-button"
              type="button"
              aria-label="Actualizar facturas"
              onClick={refresh}
              disabled={loading || Boolean(busy)}
            >
              <RefreshCw size={17} />
            </button>
          </div>
          <div className="invoice-pending__list">
            {loading ? (
              <div className="table-message">Cargando facturas…</div>
            ) : invoices.length ? invoices.map((invoice) => (
              <div className="invoice-pending__card" key={invoice.id}>
                <button
                  className={`invoice-pending__item ${selectedId === invoice.id ? 'is-selected' : ''}`}
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => {
                    setSelectedId(invoice.id);
                    setPreview(null);
                    setError('');
                    setMessage('');
                  }}
                >
                  <FileText size={19} />
                  <span>
                    <strong>{invoice.nombre_archivo}</strong>
                    <small>{new Date(invoice.fecha_creacion).toLocaleString('es-CL')}</small>
                  </span>
                  <em className={invoice.estado === processingStatus ? 'is-processing' : ''}>
                    {invoice.estado === processingStatus ? 'En proceso' : 'Pendiente'}
                  </em>
                </button>
                {invoice.estado === pendingStatus && (
                  <button
                    className="invoice-pending__delete"
                    type="button"
                    aria-label={`Eliminar factura ${invoice.nombre_archivo}`}
                    title="Eliminar factura pendiente"
                    disabled={Boolean(busy)}
                    onClick={() => {
                      setError('');
                      setInvoiceToDelete(invoice);
                    }}
                  >
                    <Trash2 size={17} />
                  </button>
                )}
              </div>
            )) : (
              <div className="empty-state compact">
                <FileText />
                <strong>No hay facturas pendientes</strong>
                <span>Las facturas subidas aparecerán aquí para revisión.</span>
              </div>
            )}
          </div>
        </aside>

        <section className="data-panel invoice-review">
          {selectedInvoice ? (
            <>
              <div className="invoice-section-heading">
                <div>
                  <h2>Revisar productos</h2>
                  <p>{selectedInvoice.nombre_archivo}</p>
                </div>
                <div className="invoice-badges">
                  <span className="invoice-status">{extractionLabels[selectedInvoice.estado_ocr] || selectedInvoice.estado_ocr}</span>
                  <span className={`invoice-status ${canEdit ? '' : 'is-processing'}`}>
                    {canEdit ? 'Pendiente de aprobación' : 'Aprobación en proceso'}
                  </span>
                </div>
              </div>
              <div className="invoice-metadata">
                <label>
                  RUT del proveedor
                  <input
                    type="text"
                    maxLength={15}
                    placeholder="76.123.456-7"
                    value={identity.rut_emisor}
                    disabled={!canEdit}
                    onChange={(event) => setIdentity((current) => ({
                      ...current,
                      rut_emisor: event.target.value,
                    }))}
                  />
                </label>
                <label>
                  Tipo de documento
                  <input
                    type="number"
                    min="1"
                    max="999"
                    placeholder="33"
                    value={identity.tipo_dte}
                    disabled={!canEdit}
                    onChange={(event) => setIdentity((current) => ({
                      ...current,
                      tipo_dte: event.target.value,
                    }))}
                  />
                </label>
                <label>
                  Folio
                  <input
                    type="text"
                    inputMode="numeric"
                    maxLength={20}
                    placeholder="12345"
                    value={identity.folio}
                    disabled={!canEdit}
                    onChange={(event) => setIdentity((current) => ({
                      ...current,
                      folio: event.target.value,
                    }))}
                  />
                </label>
              </div>
              <p className="invoice-identity-note">
                Para una factura electrónica, el tipo suele ser 33. En PDF o imagen, copia el RUT y folio que aparecen en la factura.
              </p>
              <div className="invoice-review__toolbar">
                <span>Selecciona una prenda existente para completar marca y SKU automáticamente, o crea una nueva.</span>
                <div>
                  <button
                    className="secondary-button"
                    type="button"
                    onClick={openInvoicePreview}
                    disabled={Boolean(busy)}
                  >
                    {busy === 'preview' ? <LoaderCircle className="invoice-spin" /> : <Eye size={17} />}
                    Ver factura
                  </button>
                  {canEdit && (
                    <button
                      className="secondary-button"
                      type="button"
                      onClick={() => setItems((current) => [...current, {
                        sku: '',
                        codigo_proveedor: '',
                        codigo_base: '',
                        nombre: '',
                        marca: '',
                        grupo_producto: createProductGroupId(),
                        talla: '',
                        color: '',
                        cantidad: '1',
                        precio_costo: '',
                        precio_venta: '',
                      }])}
                      disabled={Boolean(busy)}
                    >
                      <Plus size={17} /> Agregar producto
                    </button>
                  )}
                </div>
              </div>
              <datalist id="girasol-inventory-base-codes">
                {catalogue.map((product) => (
                  <option key={`${product.id}-base`} value={product.codigo_base}>
                    {product.Prenda} · {product.Marca}
                  </option>
                ))}
              </datalist>
              <datalist id="girasol-inventory-brands">
                {brands.map((brand) => (
                  <option key={brand.id} value={brand.nombre} />
                ))}
              </datalist>
              <div className="invoice-item-list">
                {items.length ? items.map((item, index) => {
                  const selectedProduct = item.sku && catalogue.find((product) =>
                    String(product.barcode || product.sku || '').trim().toLowerCase()
                      === item.sku.trim().toLowerCase(),
                  );
                  return (
                    <article className="invoice-item-card" key={`${selectedInvoice.id}-${index}`}>
                      <div className="invoice-item-card__heading">
                        <div>
                          <strong>{item.nombre || `Producto ${index + 1}`}</strong>
                          <small>Código del proveedor: {item.codigo_proveedor || 'No informado'}</small>
                        </div>
                        {canEdit && (
                          <div className="invoice-line-actions">
                            <button
                              className="secondary-button"
                              type="button"
                              disabled={Boolean(busy)}
                              onClick={() => addVariant(index)}
                            >
                              <Copy size={15} /> Agregar variante
                            </button>
                            <button
                              className="icon-button danger"
                              type="button"
                              aria-label={`Eliminar ${item.nombre || 'producto'}`}
                              disabled={Boolean(busy)}
                              onClick={() => setItems((current) => current.filter((_, itemIndex) => itemIndex !== index))}
                            >
                              <Trash2 size={17} />
                            </button>
                          </div>
                        )}
                      </div>
                      <label className="invoice-item-card__picker">
                        <span>¿La prenda ya existe en el inventario?</span>
                        <select
                          value={selectedProduct?.barcode || ''}
                          disabled={!canEdit || Boolean(busy)}
                          onChange={(event) => selectInventorySku(index, event.target.value)}
                        >
                          <option value="">No aparece: crear prenda o variante nueva</option>
                          {catalogue.filter((product) => product.barcode).map((product) => (
                            <option key={product.id} value={product.barcode}>
                              {inventoryProductLabel(product)}
                            </option>
                          ))}
                        </select>
                      </label>
                      {selectedProduct ? (
                        <div className="invoice-item-card__linked">
                          <Check size={16} />
                          Se sumará a {selectedProduct.Prenda} · {selectedProduct.Marca}
                          {selectedProduct.talla ? ` · Talla ${selectedProduct.talla}` : ''}
                          {selectedProduct.color ? ` · ${selectedProduct.color}` : ''}
                        </div>
                      ) : (
                        <p className="invoice-item-card__hint">
                          Si es nueva, indica su nombre y marca. Las marcas nuevas se agregan al aprobar.
                        </p>
                      )}
                      <div className="invoice-item-card__fields">
                        {!selectedProduct && (
                          <>
                            <label className="invoice-item-card__wide">
                              Nombre de la prenda
                              <input
                                aria-label={`Nombre de producto ${index + 1}`}
                                value={item.nombre}
                                disabled={!canEdit || Boolean(busy)}
                                onChange={(event) => changeItem(index, 'nombre', event.target.value)}
                              />
                            </label>
                            <label>
                              Marca
                              <input
                                aria-label={`Marca de producto ${index + 1}`}
                                list="girasol-inventory-brands"
                                value={item.marca}
                                placeholder="Elige o escribe una marca"
                                disabled={!canEdit || Boolean(busy)}
                                onChange={(event) => changeItem(index, 'marca', event.target.value)}
                              />
                            </label>
                          </>
                        )}
                        <label>
                          Cantidad recibida
                          <input
                            aria-label={`Cantidad de producto ${index + 1}`}
                            type="number"
                            min="1"
                            step="1"
                            value={item.cantidad}
                            disabled={!canEdit || Boolean(busy)}
                            onChange={(event) => changeItem(index, 'cantidad', event.target.value)}
                          />
                        </label>
                        <label>
                          Costo unitario
                          <input
                            aria-label={`Costo de producto ${index + 1}`}
                            type="number"
                            min="0"
                            step="1"
                            value={item.precio_costo}
                            disabled={!canEdit || Boolean(busy)}
                            onChange={(event) => changeItem(index, 'precio_costo', event.target.value)}
                          />
                          <small>Usa el costo real de la factura; se necesita para Crédito Girasol.</small>
                        </label>
                        <label>
                          Precio de venta
                          <input
                            aria-label={`Precio de venta de producto ${index + 1}`}
                            type="number"
                            min="0"
                            step="1"
                            value={item.precio_venta}
                            disabled={!canEdit || Boolean(busy)}
                            onChange={(event) => changeItem(index, 'precio_venta', event.target.value)}
                          />
                        </label>
                      </div>
                      <details className="invoice-item-card__details">
                        <summary>Más datos</summary>
                        <div className="invoice-item-card__fields">
                          <label>
                            Código del proveedor
                            <input
                              value={item.codigo_proveedor}
                              disabled={!canEdit || Boolean(busy)}
                              onChange={(event) => changeItem(index, 'codigo_proveedor', event.target.value)}
                            />
                          </label>
                          {!selectedProduct && (
                            <>
                              <label>
                                Código base interno (opcional)
                                <input
                                  list="girasol-inventory-base-codes"
                                  value={item.codigo_base}
                                  placeholder="Ej: CHA-002"
                                  disabled={!canEdit || Boolean(busy)}
                                  onChange={(event) => selectProductBase(index, event.target.value)}
                                />
                              </label>
                              <label>
                                Talla (opcional)
                                <input
                                  value={item.talla}
                                  placeholder="S, M, L…"
                                  disabled={!canEdit || Boolean(busy)}
                                  onChange={(event) => changeItem(index, 'talla', event.target.value)}
                                />
                              </label>
                              <label>
                                Color (opcional)
                                <input
                                  value={item.color}
                                  disabled={!canEdit || Boolean(busy)}
                                  onChange={(event) => changeItem(index, 'color', event.target.value)}
                                />
                              </label>
                            </>
                          )}
                        </div>
                      </details>
                    </article>
                  );
                }) : (
                  <div className="invoice-item-list__empty">
                    No se detectaron productos. Usa “Agregar producto” para ingresarlos manualmente.
                  </div>
                )}
              </div>
              {canEdit && (
                <div className="invoice-margin">
                  <label>
                    Margen sobre costo (%)
                    <input type="number" min="0" step="1" value={margin} onChange={(event) => setMargin(event.target.value)} placeholder="Ej: 50" />
                  </label>
                  <button className="secondary-button" type="button" disabled={Boolean(busy) || margin === ''} onClick={applyMargin}>
                    Calcular precios con margen
                  </button>
                </div>
              )}
              <div className="invoice-review__actions">
                {canEdit && (
                  <button className="secondary-button" type="button" disabled={Boolean(busy)} onClick={saveItems}>
                    <Save size={17} /> Guardar revisión
                  </button>
                )}
                <button
                  className="primary-button"
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={approveInvoice}
                >
                  {busy === 'approve' ? <LoaderCircle className="invoice-spin" /> : <Check />}
                  {busy === 'approve'
                    ? 'Ingresando…'
                    : canEdit
                      ? 'Aprobar e ingresar al inventario'
                      : 'Reintentar aprobación'}
                </button>
              </div>
            </>
          ) : (
            <div className="empty-state invoice-review__empty">
              <ScanLine />
              <strong>Selecciona una factura</strong>
              <span>Sube una nueva o elige una pendiente para revisar sus productos.</span>
            </div>
          )}
        </section>
      </div>

      {(error || message) && (
        <p className={`feedback invoice-feedback ${error ? 'is-error' : 'is-success'}`} role="status">
          {error || message}
        </p>
      )}

      {invoiceToDelete && (
        <div className="modal-backdrop">
          <section
            className="confirm-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="invoice-delete-title"
          >
            <button
              className="dialog-close"
              type="button"
              disabled={busy === 'delete'}
              onClick={() => setInvoiceToDelete(null)}
              aria-label="Cerrar"
            >
              <X />
            </button>
            <span className="confirm-dialog__icon danger"><Trash2 /></span>
            <h2 id="invoice-delete-title">¿Eliminar esta factura?</h2>
            <p>
              <strong>{invoiceToDelete.nombre_archivo}</strong> y su archivo se
              eliminarán. Solo se pueden borrar facturas pendientes.
            </p>
            <div className="modal-actions">
              <button
                className="secondary-button"
                type="button"
                disabled={busy === 'delete'}
                onClick={() => setInvoiceToDelete(null)}
              >
                Cancelar
              </button>
              <button
                className="danger-button"
                type="button"
                disabled={busy === 'delete'}
                onClick={deleteInvoice}
              >
                {busy === 'delete' ? 'Eliminando…' : 'Eliminar factura'}
              </button>
            </div>
          </section>
        </div>
      )}

      {preview && (
        <div className="modal-backdrop invoice-preview-backdrop" onMouseDown={() => setPreview(null)}>
          <section
            className="invoice-preview"
            role="dialog"
            aria-modal="true"
            aria-label="Vista previa de la factura"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <header>
              <strong>{preview.filename}</strong>
              <button type="button" aria-label="Cerrar vista previa" onClick={() => setPreview(null)}>
                <X />
              </button>
            </header>
            {preview.contentType === 'application/pdf' ? (
              <iframe title={`Vista previa de ${preview.filename}`} src={preview.url} />
            ) : preview.contentType.includes('xml') ? (
              <pre className="invoice-xml-preview">{preview.text}</pre>
            ) : (
              <img src={preview.url} alt={`Factura ${preview.filename}`} />
            )}
          </section>
        </div>
      )}
    </section>
  );
}
