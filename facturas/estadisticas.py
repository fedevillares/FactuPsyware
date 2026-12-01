"""Cálculos de estadísticas para el Dashboard.

Los importes de Factura son @property (se calculan desde los ítems), así que
no se pueden agregar en la base: se cargan los comprobantes una sola vez con
prefetch de ítems y se suma en Python. Para una práctica de un solo usuario
el volumen es chico y esto alcanza de sobra.

Criterio común a todo el módulo:
- Solo comprobantes AUTORIZADOS y que no sean de homologación (pruebas).
- Las Notas de Crédito restan (signo -1).
- Los montos son totales con IVA, igual que el "Total general" del reporte,
  expresados en pesos: los comprobantes en dólares se convierten con la
  cotización guardada en cada uno (`total_en_pesos`).
"""
import calendar
import datetime

from .models import Factura

MESES_CORTOS = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
DIAS_SEMANA = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
TOP_N = 5


def facturas_reales():
    """Comprobantes autorizados de producción, con cliente e ítems precargados."""
    return list(
        Factura.objects.filter(estado='AUTORIZADA')
        .exclude(entorno_emision='homologacion')
        .select_related('cliente')
        .prefetch_related('items')
        .order_by('fecha_emision', 'id')
    )


def monto_firmado(factura):
    return -factura.total_en_pesos if factura.es_nota_credito else factura.total_en_pesos


def _pct(parte, total):
    return round(parte / total * 100, 1) if total > 0 else 0.0


def _restar_meses(anio, mes, n):
    indice = anio * 12 + (mes - 1) - n
    return indice // 12, indice % 12 + 1


def facturacion_mensual(facturas, anio, mes, cantidad_meses=12):
    """Serie de los últimos `cantidad_meses` meses terminando en anio/mes.
    Cada mes trae el total y el desglose por cliente (monto y % del mes)."""
    claves = [_restar_meses(anio, mes, n) for n in range(cantidad_meses - 1, -1, -1)]
    por_mes = {clave: {} for clave in claves}
    for f in facturas:
        clave = (f.fecha_emision.year, f.fecha_emision.month)
        if clave not in por_mes:
            continue
        nombre = f.cliente.nombre_completo
        por_mes[clave][nombre] = por_mes[clave].get(nombre, 0.0) + monto_firmado(f)

    serie = []
    for (a, m) in claves:
        clientes = por_mes[(a, m)]
        total = sum(clientes.values())
        base = sum(v for v in clientes.values() if v > 0)
        desglose = [
            {'cliente': nombre, 'monto': round(monto, 2), 'pct': _pct(monto, base)}
            for nombre, monto in sorted(clientes.items(), key=lambda kv: kv[1], reverse=True)
        ]
        serie.append({
            'anio': a, 'mes': m,
            'etiqueta': f"{MESES_CORTOS[m - 1]} {a}",
            # Eje: solo el mes; el año aparece en enero y en la primera barra.
            'corta': f"{MESES_CORTOS[m - 1]} {str(a)[2:]}" if (m == 1 or (a, m) == claves[0]) else MESES_CORTOS[m - 1],
            'total': round(total, 2),
            'clientes': desglose,
            'actual': (a, m) == (anio, mes),
        })
    return serie


def facturacion_por_dia_semana(facturas):
    """Monto y % de facturación por día de la semana (según fecha de emisión)."""
    montos = [0.0] * 7
    for f in facturas:
        montos[f.fecha_emision.weekday()] += monto_firmado(f)
    base = sum(m for m in montos if m > 0)
    return [
        {'dia': DIAS_SEMANA[i], 'corto': DIAS_SEMANA[i][:3], 'monto': round(montos[i], 2), 'pct': _pct(max(montos[i], 0), base)}
        for i in range(7)
    ]


def calendario_mes(facturas, anio, mes, hoy):
    """Grilla del mes (semanas de lunes a domingo). Cada día trae lo facturado
    ese día y los cobros previstos (fecha_vto_pago) de facturas impagas.
    Las notas de crédito no tienen cobro previsto."""
    facturado = {}
    cobros = {}
    for f in facturas:
        if f.fecha_emision.year == anio and f.fecha_emision.month == mes:
            facturado[f.fecha_emision.day] = facturado.get(f.fecha_emision.day, 0.0) + monto_firmado(f)
        vto = f.fecha_vto_pago
        if vto and vto.year == anio and vto.month == mes and not f.es_nota_credito:
            cobros.setdefault(vto.day, []).append({
                'id': f.id,
                'cliente': f.cliente.nombre_completo,
                'numero': f.numero_completo,
                'monto': round(f.total_en_pesos, 2),
                'pagada': f.pagada,
                'vencida': f.esta_vencida,
            })

    maximo = max([v for v in facturado.values() if v > 0], default=0)
    semanas = []
    for semana in calendar.Calendar(firstweekday=0).monthdayscalendar(anio, mes):
        fila = []
        for dia in semana:
            if not dia:
                fila.append(None)
                continue
            monto = round(facturado.get(dia, 0.0), 2)
            pendientes = [c for c in cobros.get(dia, []) if not c['pagada']]
            fila.append({
                'dia': dia,
                'facturado': monto,
                'intensidad': round(monto / maximo, 2) if maximo and monto > 0 else 0,
                'cobros': cobros.get(dia, []),
                'pendiente': round(sum(c['monto'] for c in pendientes), 2),
                'hay_vencidos': any(c['vencida'] for c in pendientes),
                'es_hoy': datetime.date(anio, mes, dia) == hoy,
            })
        semanas.append(fila)
    return semanas


def top_facturas(facturas, n=TOP_N):
    """Comprobantes (no notas de crédito) de mayor importe."""
    candidatas = [f for f in facturas if not f.es_nota_credito]
    candidatas.sort(key=lambda f: f.total_en_pesos, reverse=True)
    return [
        {'factura': f, 'total': f.total_en_pesos}
        for f in candidatas[:n]
    ]


def top_clientes(facturas, n=TOP_N):
    """Clientes ordenados por total facturado neto de notas de crédito."""
    totales = {}
    cantidades = {}
    for f in facturas:
        totales[f.cliente] = totales.get(f.cliente, 0.0) + monto_firmado(f)
        if not f.es_nota_credito:
            cantidades[f.cliente] = cantidades.get(f.cliente, 0) + 1
    base = sum(v for v in totales.values() if v > 0)
    orden = sorted(totales.items(), key=lambda kv: kv[1], reverse=True)[:n]
    return [
        {'cliente': c, 'total': t, 'pct': _pct(max(t, 0), base), 'cantidad': cantidades.get(c, 0)}
        for c, t in orden
    ]
