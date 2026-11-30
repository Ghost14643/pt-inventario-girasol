"""API local para exponer la lógica Python existente a React/Tauri.

Este módulo conserva `backend/` como fuente de verdad y actúa como una capa
adaptadora HTTP/WebSocket. En producción Tauri lo ejecuta como sidecar.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import sys
import html
import secrets
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from mysql.connector import Error as MySQLError
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool

# Permite que el binario PyInstaller encuentre backend/ al ejecutarse como sidecar.
ROOT_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.logica import arqueo, clientes, configuracion, credito, factura_ocr, facturas, inventario, marcas, ventas  # noqa: E402

from backend.repositorios.usuarios_mariadb import (
    autenticar_usuario,
)  # noqa: E402

from backend.repositorios.ventas_mariadb import (
    registrar_venta as registrar_venta_mariadb,
)  # noqa: E402

from backend.repositorios.catalogo_mariadb import (
    listar_metodos_pago_activos,
    obtener_usuario_activo_por_rut,
    obtener_variante_por_codigo,
)
from backend.repositorios import facturas_mongodb
from backend.repositorios.ingresos_mercaderia import aplicar_factura_aprobada

TAURI_DEV_ORIGIN = os.getenv("TAURI_DEV_ORIGIN", "http://localhost:1420")
REACT_DEV_ORIGIN = os.getenv("REACT_DEV_ORIGIN", "http://localhost:5173")

app = FastAPI(title="Tienda Local API", version="0.1.0")
_logger = logging.getLogger(__name__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        TAURI_DEV_ORIGIN,
        REACT_DEV_ORIGIN,
        "tauri://localhost",
        "http://tauri.localhost",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://35.194.24.11:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
AUTH_SESSIONS: dict[str, dict[str, Any]] = {}


class LoginRequest(BaseModel):
    rut: str
    password: str


class LoginResponse(BaseModel):
    authenticated: bool
    id_usuario: int
    rut: str
    is_admin: bool = False
    token: str


class RoleUpdateRequest(BaseModel):
    id_rol: int = Field(gt=0)


class PasswordUpdateRequest(BaseModel):
    nueva_clave: str = Field(min_length=8, max_length=128)


class EmployeeCreateRequest(BaseModel):
    rut: str = Field(min_length=3, max_length=15)
    nombre: str = Field(min_length=2, max_length=60)
    clave: str = Field(min_length=8, max_length=128)




class DiscountRequest(BaseModel):
    tipo: str = Field(min_length=1, max_length=100)
    valor: float = Field(ge=0, le=1)


class InventoryCreateRequest(BaseModel):
    nombre: str
    tipo: str | None = None
    marca: str | None = None
    precio: int = Field(ge=0)
    stock: int = Field(ge=0)
    barcode: str | None = None


class InventoryStatusRequest(BaseModel):
    activo: bool


class InventoryNameRequest(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)


class InventoryCostRequest(BaseModel):
    costo_adquisicion: Decimal = Field(ge=0, max_digits=10, decimal_places=2)


class InventoryReceivingItem(BaseModel):
    tipo: Literal["existente", "nueva"]
    cantidad: int = Field(strict=True, gt=0, le=10_000)
    referencia: str | None = Field(default=None, max_length=100)

    id_variante: int | None = Field(default=None, gt=0)

    nombre: str | None = Field(default=None, max_length=100)
    barcode: str | None = Field(default=None, max_length=50)
    marca: str | None = Field(default=None, max_length=50)
    precio: int | None = Field(default=None, ge=0)
    talla: str | None = Field(default=None, max_length=10)
    color: str | None = Field(default=None, max_length=30)


class InventoryReceivingRequest(BaseModel):
    items: list[InventoryReceivingItem] = Field(min_length=1, max_length=100)


class SaleItem(BaseModel):
    id: int | str | None = None
    sku: str
    nombre: str
    cantidad: int = Field(gt=0)
    precio: int = Field(ge=0)
    merma: int = Field(default=0, ge=0)


class SaleRequest(BaseModel):
    subtotal: int = Field(ge=0)
    productos: list[SaleItem]
    descuento_total: int = Field(default=0, ge=0, le=100)
    metodo_pago: Literal["efectivo", "debito", "credito", "credito_girasol", "transferencia", "otro"] = "efectivo"
    cliente_rut: str | None = None
    metodo_pago_pie: Literal["efectivo", "debito"] = "efectivo"
    ultimos_4_digitos: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    codigo_autorizacion: str | None = Field(default=None, max_length=20)
    numero_comprobante: str | None = Field(default=None, max_length=30)
    cantidad_cuotas: int = Field(default=1, ge=1)
    pie_credito: Decimal | None = Field(default=None, ge=0)
    cuotas_credito: int = Field(default=3, ge=1, le=8)
    marca_tarjeta: str | None = Field(default=None, max_length=30)
    registrar_arqueo: bool = False


class CreditPaymentRequest(BaseModel):
    monto: Decimal = Field(gt=0)
    metodo_pago: Literal[
        "efectivo", "debito", "credito", "transferencia", "otro"
    ] = "credito"


class CreditEstimateItem(BaseModel):
    sku: str
    cantidad: int = Field(gt=0)


class CreditEstimateRequest(BaseModel):
    cliente_rut: str
    productos: list[CreditEstimateItem] = Field(min_length=1)


class MariaDbSaleItem(BaseModel):
    id_variante: int = Field(gt=0)
    cantidad: int = Field(gt=0)


class MariaDbSaleRequest(BaseModel):
    id_usuario: int = Field(gt=0)
    id_metodo_pago: int = Field(gt=0)
    items: list[MariaDbSaleItem] = Field(min_length=1)
    descuento: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    rut_cliente: int | None = None
    pie_credito: Decimal | None = Field(default=None, ge=0)
    cuotas_credito: int = Field(default=3, ge=1, le=8)


class CashOpenRequest(BaseModel):
    fecha: str


class ArqueoRequest(BaseModel):
    fecha: str
    efectivo_contado: float = Field(ge=0)
    gastos_turno: float = Field(default=0, ge=0)


class BrandCreateRequest(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)


class InvoiceLineItem(BaseModel):
    sku: str = Field(default="", max_length=50)
    codigo_proveedor: str = Field(default="", max_length=50)
    codigo_base: str = Field(default="", max_length=50)
    nombre: str = Field(default="", max_length=100)
    marca: str = Field(default="", max_length=50)
    grupo_producto: str = Field(default="", max_length=50)
    talla: str = Field(default="", max_length=10)
    color: str = Field(default="", max_length=30)
    cantidad: int = Field(gt=0)
    precio_costo: float | None = Field(default=None, ge=0)
    precio_venta: float | None = Field(default=None, ge=0)


class InvoiceItemsUpdate(BaseModel):
    items: list[InvoiceLineItem] = Field(max_length=100)
    rut_emisor: str = Field(default="", max_length=15)
    tipo_dte: str = Field(default="", max_length=3)
    folio: str = Field(default="", max_length=20)


class InvoiceReviewResponse(BaseModel):
    id: str
    nombre_archivo: str
    content_type: str
    estado: Literal[
        "PENDIENTE_APROBACION",
        "EN_PROCESO_APROBACION",
        "APROBADA",
        "ELIMINANDO",
    ]
    estado_ocr: str
    items: list[InvoiceLineItem]
    rut_emisor: str | None = None
    tipo_dte: int | None = None
    folio: str | None = None
    fecha_creacion: str
    fecha_actualizacion: str
    aprobada_por: int | None = None
    fecha_aprobacion: str | None = None


class ClientCreateRequest(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    rut: str = Field(min_length=3, max_length=15)
    celular: str
    direccion: str | None = Field(default=None, max_length=50)
    actividad_economica: str | None = Field(default=None, max_length=100)
    descripcion: str | None = Field(default=None, max_length=250)
    fono: str | None = None


class PrintRequest(BaseModel):
    payload: dict[str, Any]


@app.get("/", include_in_schema=False)
def root() -> HTMLResponse:
    return HTMLResponse(
        content="""
        <html>
            <head><title>Tienda API</title></head>
            <body>
                <h1>Tienda Local API</h1>
                <p>La API está ejecutándose correctamente.</p>
                <p>Consulta <a href="/docs">/docs</a> para ver los endpoints disponibles.</p>
            </body>
        </html>
        """
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/auth/login", response_model=LoginResponse)
def login(data: LoginRequest) -> LoginResponse:
    if not data.rut.strip() or not data.password:
        raise HTTPException(
            status_code=422,
            detail="Usuario y clave son obligatorios",
        )

    try:
        authenticated_user = autenticar_usuario(
            data.rut.strip(),
            data.password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if authenticated_user is None:
        raise HTTPException(
            status_code=401,
            detail="Usuario o contraseña incorrectos",
        )

    token = secrets.token_urlsafe(32)

    AUTH_SESSIONS[token] = {
        "id_usuario": authenticated_user["id_usuario"],
        "rut": authenticated_user["rut"],
        "is_admin": authenticated_user["is_admin"],
    }

    return LoginResponse(
        authenticated=True,
        id_usuario=authenticated_user["id_usuario"],
        rut=authenticated_user["rut"],
        is_admin=authenticated_user["is_admin"],
        token=token,
    )


@app.post("/auth/logout")
def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, bool]:
    if authorization and authorization.startswith("Bearer "):
        AUTH_SESSIONS.pop(authorization[7:], None)
    return {"ok": True}


def require_admin(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sesión administrativa requerida")
    session = AUTH_SESSIONS.get(authorization[7:])
    if not session:
        raise HTTPException(status_code=401, detail="La sesión expiró; inicia sesión nuevamente")
    if not session["is_admin"]:
        raise HTTPException(status_code=403, detail="Acceso exclusivo para administradores")
    return session


def require_session(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sesión requerida")
    session = AUTH_SESSIONS.get(authorization[7:])
    if not session:
        raise HTTPException(status_code=401, detail="La sesión expiró; inicia sesión nuevamente")
    return session


@app.get("/admin/summary")
def admin_summary(_: dict[str, Any] = Depends(require_admin)) -> dict[str, int]:
    return configuracion.resumen()


@app.get("/admin/users")
def admin_users(_: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    return configuracion.listar_usuarios()


@app.get("/admin/roles")
def admin_roles(_: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    return configuracion.listar_roles()


@app.post("/admin/users", status_code=201)
def admin_create_employee(data: EmployeeCreateRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return configuracion.crear_empleado(**data.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/admin/users/{rut}")
def admin_delete_employee(rut: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    if str(admin["rut"]).split("-", 1)[0] == str(rut).split("-", 1)[0]:
        raise HTTPException(status_code=409, detail="No puedes eliminar tu propia cuenta")
    try:
        result = configuracion.eliminar_empleado(rut)
        for token, active in list(AUTH_SESSIONS.items()):
            if str(active.get("rut", "")).split("-", 1)[0] == str(rut).split("-", 1)[0]:
                AUTH_SESSIONS.pop(token, None)
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.patch("/admin/users/{rut}/role")
def admin_update_role(rut: str, data: RoleUpdateRequest, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    if str(admin["rut"]) == str(rut):
        raise HTTPException(status_code=409, detail="No puedes modificar tu propio rol durante la sesión")
    try:
        return configuracion.actualizar_rol(rut, data.id_rol)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.patch("/admin/users/{rut}/password")
def admin_update_password(rut: str, data: PasswordUpdateRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return configuracion.cambiar_clave(rut, data.nueva_clave)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/admin/discounts")
def admin_discounts(_: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    return configuracion.listar_descuentos()


@app.post("/admin/discounts", status_code=201)
def admin_create_discount(data: DiscountRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return configuracion.guardar_descuento(data.tipo, data.valor)


@app.put("/admin/discounts/{discount_id}")
def admin_update_discount(discount_id: int, data: DiscountRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return configuracion.guardar_descuento(data.tipo, data.valor, discount_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/inventory")
def list_inventory(search: str = "", marca: str = "") -> list[dict[str, Any]]:
    return inventario.consultar_inventario_ropa(search, marca)


@app.get("/admin/inventory")
def list_admin_inventory(
    search: str = "",
    marca: str = "",
    _: dict[str, Any] = Depends(require_admin),
) -> list[dict[str, Any]]:
    try:
        return inventario.consultar_inventario_ropa(search, marca, incluir_inactivos=True)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.patch("/inventory/{id_producto}/status")
def update_inventory_status(
    id_producto: int,
    data: InventoryStatusRequest,
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return inventario.cambiar_estado_producto(id_producto, data.activo)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.patch("/inventory/{id_producto}/name")
def update_inventory_name(
    id_producto: int,
    data: InventoryNameRequest,
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return inventario.actualizar_nombre_producto(id_producto, data.nombre)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.patch("/inventory/{id_producto}/cost")
def update_inventory_cost(
    id_producto: int,
    data: InventoryCostRequest,
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return inventario.actualizar_costo_adquisicion(
            id_producto,
            data.costo_adquisicion,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/inventory/costs/reconcile")
def reconcile_inventory_costs(
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        approved_invoices = facturas_mongodb.listar_aprobadas_con_items()
        return inventario.completar_costos_desde_facturas_aprobadas(
            approved_invoices
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=503,
            detail="No fue posible consultar las facturas aprobadas",
        ) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MySQLError as exc:
        raise HTTPException(
            status_code=503,
            detail="No fue posible completar los costos desde el inventario",
        ) from exc


@app.get("/brands")
def list_brands() -> list[dict[str, Any]]:
    return marcas.obtener_marcas()


@app.post("/brands", status_code=201)
def create_brand(data: BrandCreateRequest) -> dict[str, Any]:
    try:
        return marcas.agregar_nueva_marca(data.nombre)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/inventory/summary")
def get_inventory_summary(stock_bajo_maximo: int = 5) -> dict[str, int]:
    if stock_bajo_maximo < 0:
        raise HTTPException(status_code=422, detail="El umbral no puede ser negativo")
    return inventario.obtener_resumen_inventario(stock_bajo_maximo)


@app.get("/inventory/categories")
def get_inventory_categories() -> list[dict[str, Any]]:
    return inventario.obtener_categorias()


@app.get("/inventory/barcode/{barcode}")
def get_product_by_barcode(barcode: str) -> dict[str, Any]:
    product = inventario.obtener_producto_por_codigo(barcode)
    if product is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
    return product

@app.post("/inventory/receiving")
def confirm_inventory_receiving(
    data: InventoryReceivingRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        return inventario.registrar_ingreso_mixto(
            items=[item.model_dump() for item in data.items],
            id_usuario=int(session["id_usuario"]),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/inventory/sku/{sku}")
def get_product_by_sku(sku: str) -> dict[str, Any]:
    product = inventario.obtener_producto_por_sku(sku)
    if product is None:
        raise HTTPException(status_code=404, detail="Variante no encontrada")
    return product


@app.post("/inventory")
def create_inventory_item(data: InventoryCreateRequest) -> dict[str, Any]:
    """Ejemplo de punto de entrada para altas de inventario.

    Si `backend.logica.inventario` gana una función `crear_prenda`, esta ruta la
    usa sin cambiar React. Mientras tanto devuelve 501 para evitar escribir SQL
    duplicado fuera de la capa de negocio existente.
    """
    crear_prenda = getattr(inventario, "crear_prenda", None)
    if crear_prenda is None:
        raise HTTPException(status_code=501, detail="Implementar crear_prenda en backend.logica.inventario")
    try:
        return crear_prenda(**data.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/clients")
def list_clients(search: str = "") -> list[dict[str, Any]]:
    try:
        return clientes.listar_clientas(search)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/clients/summary")
def get_clients_summary() -> dict[str, int]:
    try:
        return clientes.resumen_clientas()
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/clients", status_code=201)
def create_client(data: ClientCreateRequest) -> dict[str, Any]:
    try:
        return clientes.crear_clienta(**data.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/clients/credit-search")
def search_credit_clients(search: str = "") -> list[dict[str, Any]]:
    try:
        return clientes.buscar_clientas_credito(search)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/clients/{rut}/credit")
def get_client_credit(rut: str) -> list[dict[str, Any]]:
    try:
        clientes.obtener_clienta(rut)
        return clientes.obtener_hoja_credito(rut)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, ConnectionError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/clients/{rut}/credit/{id_credito}")
def get_client_credit_detail(rut: str, id_credito: int) -> dict[str, Any]:
    try:
        return clientes.obtener_detalle_credito(rut, id_credito)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, ConnectionError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/credits/estimate")
def estimate_credit(data: CreditEstimateRequest) -> dict[str, Any]:
    try:
        return ventas.estimar_pie_credito(
            [item.model_dump() for item in data.productos], data.cliente_rut
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/credits/{id_credito}/payments")
def add_credit_payment(
    id_credito: int,
    data: CreditPaymentRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        return credito.registrar_abono(
            id_credito,
            monto=data.monto,
            id_usuario=int(session["id_usuario"]),
            metodo_pago=data.metodo_pago,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/credit/reports")
def credit_reports(_: dict[str, Any] = Depends(require_admin)) -> dict[str, float | int]:
    try:
        return credito.indicadores_credito()
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/sales")
def create_sale(
    data: SaleRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        sale_result = ventas.registrar_venta(
            subtotal=data.subtotal,
            productos=[item.model_dump() for item in data.productos],
            descuento_total=data.descuento_total,
            metodo_pago=data.metodo_pago,
            cliente_rut=data.cliente_rut,
            metodo_pago_pie=data.metodo_pago_pie,
            ultimos_4_digitos=data.ultimos_4_digitos,
            codigo_autorizacion=data.codigo_autorizacion,
            numero_comprobante=data.numero_comprobante,
            cantidad_cuotas=data.cantidad_cuotas,
            marca_tarjeta=data.marca_tarjeta,
            pie_credito=data.pie_credito,
            cuotas_credito=data.cuotas_credito,
            id_usuario=int(session["id_usuario"]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True, "sale": sale_result}

@app.post("/sales-mariadb", status_code=201)
def create_sale_mariadb(
    data: MariaDbSaleRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    if data.id_usuario != session["id_usuario"]:
        raise HTTPException(
            status_code=403,
            detail="El usuario de la venta no coincide con la sesión activa",
        )
    try:
        result = registrar_venta_mariadb(
            id_usuario=data.id_usuario,
            id_metodo_pago=data.id_metodo_pago,
            items=[
                {
                    "id_variante": item.id_variante,
                    "cantidad": item.cantidad,
                }
                for item in data.items
            ],
            descuento=data.descuento,
            rut_cliente=data.rut_cliente,
            pie_credito=data.pie_credito,
            cuotas_credito=data.cuotas_credito,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "ok": True,
        "sale": result,
    }

@app.get("/inventory-mariadb/barcode/{codigo}")
def get_inventory_mariadb_by_code(codigo: str) -> dict[str, Any]:
    try:
        product = obtener_variante_por_codigo(codigo)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if product is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    return product


@app.get("/payment-methods-mariadb")
def get_payment_methods_mariadb() -> list[dict[str, Any]]:
    try:
        return listar_metodos_pago_activos()
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/users-mariadb/by-rut/{rut_usuario}")
def get_active_user_mariadb(rut_usuario: int) -> dict[str, Any]:
    try:
        user = obtener_usuario_activo_por_rut(rut_usuario)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if user is None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado o inactivo")

    return user

@app.get("/cash-register/status/{fecha}")
def get_cash_register_status(fecha: str) -> dict[str, Any]:
    return arqueo.estado_caja(fecha)


@app.post("/cash-register/open", status_code=201)
def open_cash_register(data: CashOpenRequest) -> dict[str, Any]:
    try:
        return arqueo.abrir_caja(data.fecha)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/cash-register/{fecha}")
def get_cash_register(fecha: str) -> dict[str, Any]:
    try:
        result = arqueo.consultar_arqueo_fecha(fecha)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return result


@app.post("/cash-register/close")
def close_cash_register(data: ArqueoRequest) -> dict[str, Any]:
    try:
        return arqueo.cerrar_caja(**data.model_dump())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/cash-register", include_in_schema=False)
def create_cash_register_legacy(data: ArqueoRequest) -> dict[str, Any]:
    return close_cash_register(data)


MAX_SCANNED_INVOICE_SIZE = 15 * 1024 * 1024
INVOICE_FILE_SIGNATURES = {
    ".pdf": ("application/pdf", lambda data: data.startswith(b"%PDF-")),
    ".jpg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".jpeg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".png": ("image/png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    ".webp": ("image/webp", lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"),
    ".xml": ("application/xml", lambda data: data.lstrip().startswith(b"<?xml") or data.lstrip().startswith(b"<")),
}


def _invoice_content_type(filename: str, content_type: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    file_type = INVOICE_FILE_SIGNATURES.get(suffix)
    if file_type is None:
        raise HTTPException(status_code=415, detail="Solo se aceptan XML de DTE, PDF o imágenes JPG, PNG y WEBP")

    expected_type, signature_matches = file_type
    allowed_types = {expected_type, "application/octet-stream"}
    if suffix == ".xml":
        allowed_types.add("text/xml")
    if content_type not in ("", *allowed_types):
        raise HTTPException(status_code=415, detail="El tipo de archivo no coincide con su extensión")
    if not signature_matches(content):
        raise HTTPException(status_code=415, detail="El archivo no tiene un formato válido")
    return expected_type


@app.post(
    "/api/facturas/escanear",
    status_code=201,
    response_model=InvoiceReviewResponse,
)
async def scan_invoice(
    factura: UploadFile = File(...),
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        content = await factura.read(MAX_SCANNED_INVOICE_SIZE + 1)
    finally:
        await factura.close()

    if not content:
        raise HTTPException(status_code=422, detail="El archivo de la factura está vacío")
    if len(content) > MAX_SCANNED_INVOICE_SIZE:
        raise HTTPException(status_code=413, detail="La factura supera el límite de 15 MB")

    raw_filename = (factura.filename or "factura").replace("\\", "/")
    filename = raw_filename.rsplit("/", 1)[-1]
    content_type = _invoice_content_type(
        filename,
        factura.content_type or "",
        content,
    )
    try:
        items, extraction_method = await run_in_threadpool(
            factura_ocr.extraer_items,
            content,
            Path(filename).suffix,
        )
        identidad_dte = (
            factura_ocr.extraer_identidad_dte_xml(content)
            if Path(filename).suffix.lower() == ".xml"
            else None
        )
        return facturas_mongodb.guardar_factura(
            content,
            filename,
            content_type,
            int(session["id_usuario"]),
            items,
            extraction_method,
            identidad_dte=identidad_dte,
        )
    except factura_ocr.OCREngineUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except facturas_mongodb.FacturaDuplicadaError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible guardar la factura en MongoDB") from exc


@app.get(
    "/api/facturas/pendientes",
    response_model=list[InvoiceReviewResponse],
)
def list_pending_invoices(
    _: dict[str, Any] = Depends(require_session),
) -> list[dict[str, Any]]:
    try:
        return facturas_mongodb.listar_pendientes()
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible consultar las facturas en MongoDB") from exc


@app.get("/api/facturas/{factura_id}/archivo")
def get_invoice_file(
    factura_id: str,
    _: dict[str, Any] = Depends(require_session),
) -> Response:
    try:
        stored_file = facturas_mongodb.obtener_archivo(factura_id)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible leer el archivo desde MongoDB") from exc
    if stored_file is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")
    content, content_type, filename = stored_file
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(filename, safe='')}"},
    )


@app.put(
    "/api/facturas/{factura_id}",
    response_model=InvoiceReviewResponse,
)
def update_invoice_items(
    factura_id: str,
    data: InvoiceItemsUpdate,
    _: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        invoice = facturas_mongodb.actualizar_items(
            factura_id,
            [item.model_dump() for item in data.items],
            identidad_dte={
                "rut_emisor": data.rut_emisor,
                "tipo_dte": data.tipo_dte,
                "folio": data.folio,
            },
        )
        if invoice is not None:
            return invoice
        existing = facturas_mongodb.obtener_factura(factura_id)
    except facturas_mongodb.FacturaDuplicadaError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible actualizar la factura en MongoDB") from exc
    if existing is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")
    raise HTTPException(status_code=409, detail="Solo se pueden editar facturas pendientes de aprobación")


@app.delete("/api/facturas/{factura_id}", status_code=204)
def delete_invoice(
    factura_id: str,
    _: dict[str, Any] = Depends(require_session),
) -> Response:
    try:
        deleted = facturas_mongodb.eliminar_factura_pendiente(factura_id)
        if deleted:
            return Response(status_code=204)
        existing = facturas_mongodb.obtener_factura(factura_id)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible eliminar la factura desde MongoDB") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if existing is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")
    raise HTTPException(status_code=409, detail="Solo se pueden eliminar facturas pendientes")


@app.put(
    "/api/facturas/{factura_id}/aprobar",
    response_model=InvoiceReviewResponse,
)
def approve_invoice(
    factura_id: str,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    try:
        invoice = facturas_mongodb.reclamar_para_aprobacion(factura_id)
        if invoice is None:
            existing = facturas_mongodb.obtener_factura(factura_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="Factura no encontrada")
            if existing["estado"] == facturas_mongodb.ESTADO_APROBADA:
                return existing
            raise HTTPException(status_code=409, detail="La factura no está disponible para aprobación")
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="No fue posible actualizar la factura en MongoDB") from exc

    try:
        if not all(invoice.get(field) for field in ("rut_emisor", "tipo_dte", "folio")):
            raise ValueError(
                "Completa el RUT emisor, tipo DTE y folio antes de aprobar la factura"
            )
        aplicar_factura_aprobada(
            factura_id,
            invoice["items"],
            int(session["id_usuario"]),
        )
    except (LookupError, ValueError) as exc:
        try:
            facturas_mongodb.devolver_a_pendiente(factura_id)
        except PyMongoError as mongo_exc:
            raise HTTPException(status_code=503, detail="No fue posible restaurar el estado pendiente") from mongo_exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MySQLError as exc:
        _logger.exception(
            "No se pudo ingresar la factura %s al inventario en MariaDB",
            factura_id,
        )
        raise HTTPException(status_code=503, detail="No fue posible actualizar el inventario en MariaDB; reintenta la aprobación") from exc

    try:
        approved = facturas_mongodb.marcar_aprobada(
            factura_id,
            int(session["id_usuario"]),
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=503,
            detail="El stock se aplicó; vuelve a intentar aprobar para sincronizar el estado",
        ) from exc
    if approved is None:
        raise HTTPException(status_code=503, detail="No fue posible confirmar la aprobación de la factura")
    return approved


def _verify_invoice_token(token: str | None) -> None:
    expected = os.getenv("FACTURA_UPLOAD_TOKEN")
    if not expected:
        raise HTTPException(status_code=503, detail="Configura FACTURA_UPLOAD_TOKEN para habilitar la carga")
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Token de carga inválido")


@app.get("/facturas/subir", response_class=HTMLResponse)
def invoice_upload_page(token: str | None = None) -> str:
    _verify_invoice_token(token)
    safe_token = html.escape(token or "", quote=True)
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Subir factura</title><style>*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:#191a15;color:#292923;font:15px system-ui}}.card{{width:min(100%,480px);padding:28px;border-radius:22px;background:#fff;box-shadow:0 24px 70px #0007}}h1{{margin:0 0 7px;font:700 30px Georgia,serif}}p{{margin:0 0 24px;color:#74736b}}.drop{{display:block;padding:28px 18px;border:2px dashed #d7c264;border-radius:16px;text-align:center;background:#fffaf0}}.drop b,.drop span{{display:block}}.drop span{{margin-top:7px;color:#888;font-size:12px}}input[type=file]{{width:100%;margin-top:16px}}button{{width:100%;margin-top:20px;padding:14px;border:0;border-radius:12px;background:#f4c62f;font-weight:800;font-size:15px}}button:disabled{{opacity:.55}}.msg{{margin:15px 0 0;text-align:center;font-size:13px}}.ok{{color:#197a50}}.error{{color:#b6403a}}</style></head><body><main class="card"><h1>Subir factura</h1><p>Toma una foto o selecciona una imagen/PDF.</p><form id="form"><input type="hidden" name="token" value="{safe_token}"><label class="drop"><b>Seleccionar archivo</b><span>Imagen o PDF · máximo 15 MB</span><input name="factura" type="file" accept="image/*,application/pdf,.pdf" required></label><button>Guardar factura</button><p id="msg" class="msg"></p></form></main><script>const f=document.querySelector('#form'),b=f.querySelector('button'),m=document.querySelector('#msg');f.onsubmit=async e=>{{e.preventDefault();b.disabled=true;b.textContent='Subiendo…';m.textContent='';try{{const r=await fetch('/facturas/upload',{{method:'POST',body:new FormData(f)}}),d=await r.json();if(!r.ok)throw new Error(d.detail||'No fue posible subir la factura');m.className='msg ok';m.textContent='Factura guardada correctamente';f.reset()}}catch(e){{m.className='msg error';m.textContent=e.message}}finally{{b.disabled=false;b.textContent='Guardar factura'}}}}</script></body></html>"""


async def _receive_invoice(factura: UploadFile, token: str | None) -> dict[str, Any]:
    _verify_invoice_token(token)
    data = await factura.read(facturas.MAX_FILE_SIZE + 1)
    filename = factura.filename or "factura"
    await factura.close()
    try:
        return facturas.guardar_factura(data, filename)
    except ValueError as exc:
        raise HTTPException(status_code=413 if "límite" in str(exc) else 415, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/facturas/upload", status_code=201)
async def upload_invoice(factura: UploadFile = File(...), token: str | None = Form(None)) -> dict[str, Any]:
    return await _receive_invoice(factura, token)


@app.post("/subir_factura", status_code=201, include_in_schema=False)
async def upload_invoice_legacy(factura: UploadFile = File(...), token: str | None = Form(None)) -> dict[str, Any]:
    return await _receive_invoice(factura, token)


@app.post("/peripherals/print")
def print_receipt(data: PrintRequest) -> dict[str, bool]:
    printer = importlib.import_module("backend.printer_test")
    printer.imprimir_boleta_abono(**data.payload)
    return {"ok": True}


@app.websocket("/ws/scanner")
async def scanner_events(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        while True:
            # Adaptador inicial: el frontend puede enviar códigos capturados por un lector HID.
            # El lector HID envía el código al adaptador WebSocket.
            barcode = await websocket.receive_text()
            await websocket.send_json({"type": "barcode", "barcode": barcode})
    except WebSocketDisconnect:
        return


async def wait_until_cancelled() -> None:
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.getenv("TIENDA_API_HOST", "127.0.0.1"), port=int(os.getenv("TIENDA_API_PORT", "8765")))
