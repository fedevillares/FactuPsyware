"""
Tests de las barreras de seguridad e integridad del flujo de facturas.

Ninguno de estos tests llama a AFIP: cubren exclusivamente las validaciones
que cortan ANTES de contactar a ARCA (guardas de emisión, borrado, permisos
y restricciones de unicidad). El flujo real contra AFIP se prueba a mano
en homologación.
"""
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from clientes.models import Cliente
from .models import Factura, FacturaItem


def crear_cliente():
    return Cliente.objects.create(
        nombre_completo='Cliente de Prueba',
        tipo_documento='99',
        numero_documento='',
        condicion_iva='CF',
    )


def crear_factura(cliente, **kwargs):
    defaults = {'tipo_comprobante': '6', 'punto_venta': 1}
    defaults.update(kwargs)
    factura = Factura.objects.create(cliente=cliente, **defaults)
    FacturaItem.objects.create(
        factura=factura, cantidad=1, precio_unitario=100,
        alicuota_iva='5', descripcion_personalizada='Item de prueba',
    )
    return factura


class ListadoFacturasPaginacionTests(TestCase):
    """El listado de producción pagina de a 100; las métricas del encabezado
    (mes, pendientes de cobro, vencidas) se calculan sobre el filtro
    completo, no sobre la página actual."""

    def setUp(self):
        self.user = User.objects.create_user('tester_pag', password='clave-de-test')
        self.client.force_login(self.user)
        self.cliente = crear_cliente()
        self.url = reverse('listado_facturas')

    def test_pagina_1_trae_100_y_pagina_2_el_resto(self):
        for _ in range(105):
            crear_factura(self.cliente)

        respuesta = self.client.get(self.url)
        self.assertEqual(len(respuesta.context['facturas_produccion']), 100)
        self.assertContains(respuesta, 'Página 1 de 2')

        respuesta_p2 = self.client.get(self.url, {'page': 2})
        self.assertEqual(len(respuesta_p2.context['facturas_produccion']), 5)

    def test_metricas_no_cambian_entre_paginas(self):
        for _ in range(105):
            crear_factura(self.cliente)

        respuesta_p1 = self.client.get(self.url)
        respuesta_p2 = self.client.get(self.url, {'page': 2})

        self.assertEqual(respuesta_p1.context['cantidad_mes'], 105)
        self.assertEqual(respuesta_p1.context['cantidad_mes'], respuesta_p2.context['cantidad_mes'])
        self.assertEqual(respuesta_p1.context['pendientes_cobro'], respuesta_p2.context['pendientes_cobro'])

    def test_homologacion_no_se_pagina(self):
        for _ in range(3):
            crear_factura(self.cliente, entorno_emision='homologacion')

        respuesta = self.client.get(self.url)
        self.assertEqual(len(respuesta.context['facturas_homologacion']), 3)

    def test_filtro_q_se_conserva_en_el_link_de_paginacion(self):
        for _ in range(101):
            crear_factura(self.cliente)

        respuesta = self.client.get(self.url, {'q': 'Cliente de Prueba'})
        self.assertContains(respuesta, 'page=2&q=Cliente%20de%20Prueba')


class DetalleFacturaClienteLinkTests(TestCase):
    """El nombre del cliente en el detalle de factura debe enlazar a su
    ficha 360 del CRM."""

    def setUp(self):
        self.user = User.objects.create_user('tester_detalle', password='clave-de-test')
        self.client.force_login(self.user)
        self.cliente = crear_cliente()
        self.factura = crear_factura(self.cliente)

    def test_cliente_enlaza_a_ficha_360(self):
        respuesta = self.client.get(reverse('detalle_factura', args=[self.factura.id]))
        self.assertContains(respuesta, f'href="/crm/clientes/{self.cliente.id}/"')


class NavPrincipalTests(TestCase):
    """CRM debe aparecer antes que Clientes en la nav, y tiene que haber
    forma de cerrar sesión y llegar al admin."""

    def setUp(self):
        self.user = User.objects.create_user('tester_nav', password='clave-de-test')
        self.client.force_login(self.user)

    def test_crm_antes_que_clientes(self):
        respuesta = self.client.get(reverse('listado_facturas'))
        contenido = respuesta.content.decode()
        self.assertLess(contenido.index('>CRM<'), contenido.index('>Clientes<'))

    def test_hay_link_de_cerrar_sesion_y_admin(self):
        respuesta = self.client.get(reverse('listado_facturas'))
        self.assertContains(respuesta, reverse('logout'))
        self.assertContains(respuesta, reverse('admin:index'))


class LoginRequeridoTests(TestCase):
    """Ninguna vista de facturas debe ser accesible sin iniciar sesión."""

    def test_vistas_redirigen_a_login_sin_sesion(self):
        cliente = crear_cliente()
        factura = crear_factura(cliente)
        urls = [
            reverse('listado_facturas'),
            reverse('detalle_factura', args=[factura.id]),
            reverse('comprobante_factura', args=[factura.id]),
            reverse('comprobante_preview', args=[factura.id]),
            reverse('reporte_mensual'),
        ]
        for url in urls:
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 302, url)
            self.assertIn('/accounts/login/', respuesta['Location'], url)


class EmitirGuardasTests(TestCase):
    """El POST de emisión debe validar entorno y confirmación en el servidor."""

    def setUp(self):
        self.user = User.objects.create_user('tester', password='clave-de-test')
        self.client.force_login(self.user)
        self.factura = crear_factura(crear_cliente())
        self.url = reverse('emitir_factura', args=[self.factura.id])

    def test_get_no_emite_solo_redirige(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 302)
        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, 'BORRADOR')

    def test_entorno_faltante_rechazado(self):
        respuesta = self.client.post(self.url, {})
        self.assertContains(respuesta, 'Elegí si esta autorización')
        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, 'BORRADOR')

    def test_entorno_invalido_rechazado(self):
        respuesta = self.client.post(self.url, {'entorno': 'otra-cosa'})
        self.assertContains(respuesta, 'Elegí si esta autorización')
        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, 'BORRADOR')

    def test_produccion_sin_confirmacion_rechazada(self):
        respuesta = self.client.post(self.url, {'entorno': 'produccion'})
        self.assertContains(respuesta, 'tenés que escribir')
        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, 'BORRADOR')

    def test_produccion_con_confirmacion_incorrecta_rechazada(self):
        respuesta = self.client.post(self.url, {
            'entorno': 'produccion', 'confirmacion_real': 'SI',
        })
        self.assertContains(respuesta, 'tenés que escribir')
        self.factura.refresh_from_db()
        self.assertEqual(self.factura.estado, 'BORRADOR')


class EliminarFacturaTests(TestCase):
    """Las guardas de borrado protegen los comprobantes fiscales reales."""

    def setUp(self):
        self.user = User.objects.create_user('tester', password='clave-de-test')
        self.client.force_login(self.user)
        self.cliente = crear_cliente()

    def _eliminar(self, factura):
        return self.client.post(reverse('eliminar_factura', args=[factura.id]))

    def test_borrador_se_puede_eliminar(self):
        factura = crear_factura(self.cliente)
        self._eliminar(factura)
        self.assertFalse(Factura.objects.filter(id=factura.id).exists())

    def test_autorizada_produccion_no_se_elimina(self):
        factura = crear_factura(
            self.cliente, estado='AUTORIZADA', numero=1,
            cae='12345678901234', entorno_emision='produccion',
        )
        self._eliminar(factura)
        self.assertTrue(Factura.objects.filter(id=factura.id).exists())

    def test_autorizada_homologacion_si_se_elimina(self):
        factura = crear_factura(
            self.cliente, estado='AUTORIZADA', numero=1,
            cae='12345678901234', entorno_emision='homologacion',
        )
        self._eliminar(factura)
        self.assertFalse(Factura.objects.filter(id=factura.id).exists())

    def test_emitiendo_no_se_elimina(self):
        # Una factura EMITIENDO puede tener CAE otorgado en AFIP sin guardar:
        # borrarla destruiría el único rastro local del comprobante.
        factura = crear_factura(self.cliente, estado='EMITIENDO')
        self._eliminar(factura)
        self.assertTrue(Factura.objects.filter(id=factura.id).exists())

    def test_borrado_masivo_solo_toca_homologacion(self):
        de_prueba = crear_factura(
            self.cliente, estado='AUTORIZADA', numero=1,
            cae='111', entorno_emision='homologacion',
        )
        real = crear_factura(
            self.cliente, estado='AUTORIZADA', numero=1, punto_venta=3,
            cae='222', entorno_emision='produccion',
        )
        emitiendo = crear_factura(self.cliente, estado='EMITIENDO', punto_venta=5)
        self.client.post(reverse('eliminar_facturas_homologacion'))
        self.assertFalse(Factura.objects.filter(id=de_prueba.id).exists())
        self.assertTrue(Factura.objects.filter(id=real.id).exists())
        self.assertTrue(Factura.objects.filter(id=emitiendo.id).exists())


class UnicidadNumeroTests(TestCase):
    """El número de comprobante es único por entorno + punto de venta + tipo."""

    def setUp(self):
        self.cliente = crear_cliente()

    def test_mismo_numero_en_entornos_distintos_permitido(self):
        crear_factura(
            self.cliente, numero=1, entorno_emision='homologacion',
            estado='AUTORIZADA', cae='111',
        )
        # No debe levantar IntegrityError: mismo numero/pto/tipo, otro entorno.
        crear_factura(
            self.cliente, numero=1, entorno_emision='produccion',
            estado='AUTORIZADA', cae='222',
        )
        self.assertEqual(Factura.objects.filter(numero=1).count(), 2)

    def test_mismo_numero_en_mismo_entorno_bloqueado(self):
        crear_factura(
            self.cliente, numero=1, entorno_emision='produccion',
            estado='AUTORIZADA', cae='111',
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_factura(
                self.cliente, numero=1, entorno_emision='produccion',
                estado='AUTORIZADA', cae='222',
            )


class NotaCreditoSinCobroTests(TestCase):
    """Las notas de crédito se saldan en el momento: sin estado de cobro,
    nunca vencidas, y con vencimiento = hoy (ARCA 10036)."""

    def setUp(self):
        import datetime
        self.hoy = datetime.date.today()
        self.user = User.objects.create_user('tester_nc', password='clave-de-test')
        self.client.force_login(self.user)
        self.cliente = crear_cliente()
        self.original = crear_factura(
            self.cliente, cae='12345678901234', estado='AUTORIZADA',
            fecha_vto_pago=self.hoy - datetime.timedelta(days=30),
        )

    def test_generar_nota_credito_vence_hoy(self):
        self.client.post(reverse('generar_nota', args=[self.original.id, 'credito']))
        nota = Factura.objects.get(factura_asociada=self.original)
        self.assertEqual(nota.fecha_vto_pago, self.hoy)

    def test_nota_credito_nunca_esta_vencida(self):
        nota = crear_factura(
            self.cliente, tipo_comprobante='8', estado='AUTORIZADA',
            fecha_vto_pago=self.hoy.replace(year=self.hoy.year - 1),
        )
        self.assertFalse(nota.esta_vencida)
        self.assertTrue(self.original.esta_vencida)

    def test_detalle_nota_credito_sin_bloque_de_cobro(self):
        nota = crear_factura(self.cliente, tipo_comprobante='8', estado='AUTORIZADA', cae='999')
        respuesta = self.client.get(reverse('detalle_factura', args=[nota.id]))
        self.assertNotContains(respuesta, 'Cobro y retenciones')

    def test_reporte_no_cuenta_nota_credito_como_pendiente(self):
        nota = crear_factura(self.cliente, tipo_comprobante='8', estado='AUTORIZADA', cae='999')
        respuesta = self.client.get(reverse('reporte_mensual'), {
            'mes': nota.fecha_emision.month, 'anio': nota.fecha_emision.year,
        })
        from .templatetags.factura_extras import resumen_cobros
        cobros = resumen_cobros(respuesta.context['facturas_mes'])
        self.assertEqual(cobros['cantidad_pendientes'], 1)
        self.assertEqual(cobros['cantidad_pagadas'], 0)
        self.assertEqual(respuesta.context['cantidad_notas_credito'], 1)


class DashboardTests(TestCase):
    """Estadísticas del dashboard: solo producción autorizada, NC restan."""

    def setUp(self):
        import datetime
        self.user = User.objects.create_user('admin', password='x')
        self.client.force_login(self.user)
        self.hoy = datetime.date.today()
        self.cliente_a = crear_cliente()
        self.cliente_b = Cliente.objects.create(
            nombre_completo='Otro Cliente', tipo_documento='96',
            numero_documento='30111222', condicion_iva='CF',
        )
        # 121 c/u (100 + 21% IVA)
        crear_factura(self.cliente_a, estado='AUTORIZADA', entorno_emision='produccion', numero=1)
        crear_factura(self.cliente_a, estado='AUTORIZADA', entorno_emision='produccion', numero=2)
        crear_factura(self.cliente_b, estado='AUTORIZADA', entorno_emision='produccion', numero=3)
        crear_factura(self.cliente_b, tipo_comprobante='8', estado='AUTORIZADA', entorno_emision='produccion', numero=1)
        # No deben contar:
        crear_factura(self.cliente_b, estado='AUTORIZADA', entorno_emision='homologacion', numero=99)
        crear_factura(self.cliente_b, estado='BORRADOR')

    def test_dashboard_responde_y_suma_bien(self):
        r = self.client.get(reverse('dashboard'))
        self.assertEqual(r.status_code, 200)
        # 3 facturas de 121 menos una NC de 121
        self.assertAlmostEqual(r.context['total_mes'], 242.0, places=2)
        self.assertEqual(r.context['cantidad_mes'], 3)

    def test_serie_mensual_desglosa_por_cliente(self):
        r = self.client.get(reverse('dashboard'))
        serie = r.context['serie_mensual']
        self.assertEqual(len(serie), 12)
        actual = serie[-1]
        self.assertTrue(actual['actual'])
        por_cliente = {c['cliente']: c for c in actual['clientes']}
        self.assertAlmostEqual(por_cliente['Cliente de Prueba']['monto'], 242.0, places=2)
        self.assertAlmostEqual(por_cliente['Otro Cliente']['monto'], 0.0, places=2)
        self.assertEqual(por_cliente['Cliente de Prueba']['pct'], 100.0)

    def test_top_clientes_y_facturas(self):
        r = self.client.get(reverse('dashboard'))
        top = r.context['top_clientes_historico']
        self.assertEqual(top[0]['cliente'], self.cliente_a)
        self.assertEqual(top[0]['cantidad'], 2)
        # Las NC no aparecen en el top de facturas
        self.assertTrue(all(not f['factura'].es_nota_credito for f in r.context['top_facturas_historico']))
        self.assertEqual(len(r.context['top_facturas_historico']), 3)

    def test_mes_invalido_cae_al_actual(self):
        r = self.client.get(reverse('dashboard'), {'mes': '13', 'anio': 'abc'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['mes'], self.hoy.month)

    def test_calendario_marca_cobro_previsto(self):
        import datetime
        vto = self.hoy.replace(day=1) + datetime.timedelta(days=27)
        if vto.month != self.hoy.month:
            vto = self.hoy.replace(day=28)
        crear_factura(self.cliente_a, estado='AUTORIZADA', entorno_emision='produccion',
                      numero=10, fecha_vto_pago=vto)
        r = self.client.get(reverse('dashboard'))
        dias = {d['dia']: d for s in r.context['calendario'] for d in s if d}
        self.assertEqual(len(dias[vto.day]['cobros']), 1)
        self.assertAlmostEqual(dias[vto.day]['pendiente'], 121.0, places=2)

    def test_tareas_crm_pendientes(self):
        from crm.models import Actividad, Lead
        lead = Lead.objects.create(nombre='Lead X')
        Actividad.objects.create(lead=lead, titulo='Llamar', fecha=self.hoy)
        Actividad.objects.create(lead=lead, titulo='Ya hecha', fecha=self.hoy, hecha=True)
        r = self.client.get(reverse('dashboard'))
        self.assertEqual(r.context['actividades_pendientes_count'], 1)
        self.assertContains(r, 'Llamar')
        self.assertNotContains(r, 'Ya hecha')


class ReporteSinHomologacionTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('admin', password='x'))
        cliente = crear_cliente()
        crear_factura(cliente, estado='AUTORIZADA', entorno_emision='produccion', numero=1)
        crear_factura(cliente, estado='AUTORIZADA', entorno_emision='homologacion', numero=1)

    def test_reporte_excluye_homologacion(self):
        r = self.client.get(reverse('reporte_mensual'))
        self.assertEqual(r.context['cantidad_total'], 1)


class NuevaFacturaValidacionItemsTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('admin', password='x'))
        self.cliente = crear_cliente()

    def _post(self, cantidad, precio):
        return self.client.post(reverse('nueva_factura'), {
            'cliente': self.cliente.id, 'tipo_comprobante': '6', 'punto_venta': '1',
            'condicion_venta': 'TRANSFERENCIA',
            'nuevo_servicio[]': [''], 'nueva_descripcion[]': ['Sesión'],
            'nueva_cantidad[]': [cantidad], 'nuevo_precio[]': [precio], 'nueva_alicuota[]': ['5'],
        })

    def test_cantidad_cero_rechazada(self):
        r = self._post('0', '100')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Factura.objects.count(), 0)

    def test_precio_negativo_rechazado(self):
        self._post('1', '-5')
        self.assertEqual(Factura.objects.count(), 0)

    def test_nan_rechazado(self):
        self._post('NaN', '100')
        self.assertEqual(Factura.objects.count(), 0)

    def test_item_valido_crea_factura(self):
        r = self._post('1', '100')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Factura.objects.count(), 1)


class ReporteSelectorAnioTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('admin', password='x'))

    def test_selector_de_anio_sin_separador_de_miles(self):
        # Con USE_THOUSAND_SEPARATOR el año salía "2.026" y el GET no se podía leer.
        import datetime
        r = self.client.get(reverse('reporte_mensual'))
        anio = datetime.date.today().year
        self.assertContains(r, f'value="{anio}"')
        self.assertNotContains(r, f'value="{anio // 1000}.{anio % 1000:03d}"')
