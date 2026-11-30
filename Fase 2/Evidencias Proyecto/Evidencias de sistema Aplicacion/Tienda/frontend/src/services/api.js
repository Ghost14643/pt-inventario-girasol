import axios from "axios";

const configuredApiUrl =
  import.meta.env.VITE_API_URL || import.meta.env.VITE_API_BASE_URL;
const loopbackHosts = ["localhost", "127.0.0.1", "0.0.0.0"];
const configuredApiIsLoopback =
  configuredApiUrl && loopbackHosts.includes(new URL(configuredApiUrl).hostname);
const frontendIsRemote = !loopbackHosts.includes(window.location.hostname);

export const API_BASE_URL =
  configuredApiUrl && !(configuredApiIsLoopback && frontendIsRemote)
    ? configuredApiUrl
    : "http://35.194.24.11:8765";

export const api = axios.create({ baseURL: API_BASE_URL, timeout: 10000 });
api.interceptors.request.use((config) => {
  try {
    const session = JSON.parse(localStorage.getItem("girasol:session"));
    if (session?.token)
      config.headers.Authorization = `Bearer ${session.token}`;
  } catch {
    /* sesión inexistente o inválida */
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (
      error.response?.status === 401 &&
      !error.config?.url?.includes("/auth/login") &&
      localStorage.getItem("girasol:session")
    ) {
      localStorage.removeItem("girasol:session");
      window.dispatchEvent(new Event("girasol:session-expired"));
    }
    return Promise.reject(error);
  },
);

export const authService = {
  login: (rut, password) =>
    api.post("/auth/login", { rut, password }).then((r) => r.data),
  logout: () => api.post("/auth/logout"),
};
export const inventoryService = {
  list: (search = "", marca = "") =>
    api.get("/inventory", { params: { search, marca } }).then((r) => r.data),
  listAdmin: (search = "", marca = "") =>
    api
      .get("/admin/inventory", { params: { search, marca } })
      .then((r) => r.data),
  setActive: (id, activo) =>
    api.patch(`/inventory/${id}/status`, { activo }).then((r) => r.data),
  updateName: (id, nombre) =>
    api.patch(`/inventory/${id}/name`, { nombre }).then((r) => r.data),
  updateCost: (id, costo_adquisicion) =>
    api
      .patch(`/inventory/${id}/cost`, { costo_adquisicion })
      .then((r) => r.data),
  reconcileCostsFromInvoices: () =>
    api.post("/inventory/costs/reconcile").then((r) => r.data),
  summary: (stockLowMax = 5) =>
    api
      .get("/inventory/summary", { params: { stock_bajo_maximo: stockLowMax } })
      .then((r) => r.data),
  categories: () => api.get("/inventory/categories").then((r) => r.data),
  byBarcode: (barcode) =>
    api.get(`/inventory/barcode/${barcode}`).then((r) => r.data),
  bySku: (sku) =>
    api.get(`/inventory/sku/${encodeURIComponent(sku)}`).then((r) => r.data),
  create: (payload) => api.post("/inventory", payload).then((r) => r.data),
  lookupForReceiving: (barcode) =>
    api
      .get(`/inventory/barcode/${encodeURIComponent(barcode)}`)
      .then((response) => response.data),
  confirmReceiving: (items) =>
    api
      .post("/inventory/receiving", { items })
      .then((response) => response.data),
};

export const invoiceService = {
  scan: (file) => {
    const form = new FormData();
    form.append("factura", file);
    return api
      .post("/api/facturas/escanear", form, { timeout: 180000 })
      .then((r) => r.data);
  },
  pending: () => api.get("/api/facturas/pendientes").then((r) => r.data),
  file: (id) =>
    api.get(`/api/facturas/${encodeURIComponent(id)}/archivo`, { responseType: "blob" }).then((r) => r.data),
  saveItems: (id, items, identity) =>
    api.put(`/api/facturas/${encodeURIComponent(id)}`, { items, ...identity }).then((r) => r.data),
  approve: (id) =>
    api.put(`/api/facturas/${encodeURIComponent(id)}/aprobar`).then((r) => r.data),
  remove: (id) =>
    api.delete(`/api/facturas/${encodeURIComponent(id)}`),
};

export const salesService = {
  create: (payload) => api.post("/sales", payload).then((r) => r.data),
  estimateCredit: (payload) =>
    api.post("/credits/estimate", payload).then((r) => r.data),
};
export const scannerWsUrl = () =>
  API_BASE_URL.replace(/^http/, "ws") + "/ws/scanner";

export const cashService = {
  status: (fecha) =>
    api.get(`/cash-register/status/${fecha}`).then((r) => r.data),
  open: (fecha) =>
    api.post("/cash-register/open", { fecha }).then((r) => r.data),
  get: (fecha) => api.get(`/cash-register/${fecha}`).then((r) => r.data),
  close: (payload) =>
    api.post("/cash-register/close", payload).then((r) => r.data),
};

export const clientService = {
  list: (search = "") =>
    api.get("/clients", { params: { search } }).then((r) => r.data),
  summary: () => api.get("/clients/summary").then((r) => r.data),
  create: (payload) => api.post("/clients", payload).then((r) => r.data),
  credit: (rut) => api.get(`/clients/${rut}/credit`).then((r) => r.data),
  creditDetail: (rut, id) =>
    api.get(`/clients/${rut}/credit/${id}`).then((r) => r.data),
  recordCreditPayment: (id, monto, metodo_pago = "credito") =>
    api
      .post(`/credits/${id}/payments`, { monto, metodo_pago })
      .then((r) => r.data),
  creditReports: () => api.get("/credit/reports").then((r) => r.data),
  creditSearch: (search) =>
    api
      .get("/clients/credit-search", { params: { search } })
      .then((r) => r.data),
};

export const brandService = {
  list: () => api.get("/brands").then((r) => r.data),
  create: (nombre) => api.post("/brands", { nombre }).then((r) => r.data),
};

export const adminService = {
  summary: () => api.get("/admin/summary").then((r) => r.data),
  users: () => api.get("/admin/users").then((r) => r.data),
  roles: () => api.get("/admin/roles").then((r) => r.data),
  createEmployee: (payload) =>
    api.post("/admin/users", payload).then((r) => r.data),
  deleteEmployee: (rut) =>
    api.delete(`/admin/users/${rut}`).then((r) => r.data),
  updateRole: (rut, id_rol) =>
    api.patch(`/admin/users/${rut}/role`, { id_rol }).then((r) => r.data),
  updatePassword: (rut, nueva_clave) =>
    api
      .patch(`/admin/users/${rut}/password`, { nueva_clave })
      .then((r) => r.data),
  discounts: () => api.get("/admin/discounts").then((r) => r.data),
  createDiscount: (tipo, valor) =>
    api.post("/admin/discounts", { tipo, valor }).then((r) => r.data),
  saveDiscount: (id, tipo, valor) =>
    api.put(`/admin/discounts/${id}`, { tipo, valor }).then((r) => r.data),
};
