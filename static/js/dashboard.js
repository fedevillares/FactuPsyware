// Dashboard de estadísticas: gráfico de barras mensual con tooltip por
// cliente, detalle del calendario y controles "mes / histórico".
(function () {
    'use strict';

    var fmt = new Intl.NumberFormat('es-AR', { style: 'currency', currency: 'ARS', minimumFractionDigits: 2 });
    function dinero(v) { return fmt.format(v || 0); }
    function leerJSON(id) {
        var el = document.getElementById(id);
        return el ? JSON.parse(el.textContent) : null;
    }
    function el(tag, clase, texto) {
        var n = document.createElement(tag);
        if (clase) n.className = clase;
        if (texto != null) n.textContent = texto;
        return n;
    }

    // ---------- Controles segmentados ----------
    document.querySelectorAll('.seg[data-seg]').forEach(function (seg) {
        var grupo = seg.getAttribute('data-seg');
        seg.addEventListener('click', function (ev) {
            var btn = ev.target.closest('button[data-valor]');
            if (!btn) return;
            var valor = btn.getAttribute('data-valor');
            seg.querySelectorAll('button').forEach(function (b) {
                b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
            });
            document.querySelectorAll('[data-vista^="' + grupo + ':"]').forEach(function (panel) {
                panel.hidden = panel.getAttribute('data-vista') !== grupo + ':' + valor;
            });
        });
    });

    // ---------- Gráfico de barras ----------
    var serie = leerJSON('serieMensual') || [];
    var chart = document.getElementById('barChart');
    var labels = document.getElementById('barLabels');
    if (chart && serie.length) {
        var maximo = Math.max.apply(null, serie.map(function (m) { return Math.abs(m.total); }).concat([1]));
        var tip = el('div', 'chart-tip');
        tip.setAttribute('role', 'tooltip');
        tip.id = 'chartTip';
        document.body.appendChild(tip);

        serie.forEach(function (m, i) {
            var col = el('div', 'bar-col' + (m.actual ? ' is-actual' : '') + (m.total < 0 ? ' is-negativo' : ''));
            col.tabIndex = 0;
            col.setAttribute('role', 'listitem');
            col.setAttribute('aria-label', m.etiqueta + ': ' + dinero(m.total));
            col.setAttribute('aria-describedby', 'chartTip');
            var bar = el('div', 'bar');
            bar.style.height = (Math.abs(m.total) / maximo * 100).toFixed(2) + '%';
            col.appendChild(bar);
            chart.appendChild(col);

            var lab = el('span', m.actual ? 'is-actual' : '', m.corta);
            lab.title = m.etiqueta;
            labels.appendChild(lab);

            function mostrar() { pintarTip(m, col); }
            col.addEventListener('mouseenter', mostrar);
            col.addEventListener('focus', mostrar);
            col.addEventListener('mouseleave', ocultar);
            col.addEventListener('blur', ocultar);
        });

        function ocultar() { tip.classList.remove('is-visible'); }
        window.addEventListener('scroll', ocultar, { passive: true });

        function pintarTip(m, col) {
            tip.textContent = '';
            tip.appendChild(el('h3', '', m.etiqueta));
            tip.appendChild(el('div', 'tip-total', 'Total ' + dinero(m.total)));
            if (!m.clientes.length) {
                tip.appendChild(el('div', 'tip-pct', 'Sin facturación este mes.'));
            }
            m.clientes.slice(0, 8).forEach(function (c) {
                var fila = el('div', 'tip-row');
                fila.appendChild(el('span', 'tip-nombre', c.cliente));
                fila.appendChild(el('span', 'tip-monto', dinero(c.monto)));
                var barra = el('span', 'tip-bar');
                var relleno = el('i');
                relleno.style.width = Math.max(c.pct, 0) + '%';
                barra.appendChild(relleno);
                fila.appendChild(barra);
                fila.appendChild(el('span', 'tip-pct', c.pct.toLocaleString('es-AR') + '% del mes'));
                tip.appendChild(fila);
            });
            if (m.clientes.length > 8) {
                tip.appendChild(el('div', 'tip-pct', '+ ' + (m.clientes.length - 8) + ' clientes más'));
            }
            // Posición: arriba de la barra; si no entra, al costado. Nunca
            // fuera de la ventana.
            tip.classList.add('is-visible');
            var r = col.firstChild.getBoundingClientRect();
            var margen = 8;
            var izq = r.left + r.width / 2 - tip.offsetWidth / 2;
            var arriba = r.top - tip.offsetHeight - 10;
            if (arriba < margen) {
                arriba = Math.min(Math.max(r.top, margen), window.innerHeight - tip.offsetHeight - margen);
                izq = r.right + 12;
                if (izq + tip.offsetWidth > window.innerWidth - margen) izq = r.left - tip.offsetWidth - 12;
            }
            izq = Math.min(Math.max(izq, margen), window.innerWidth - tip.offsetWidth - margen);
            tip.style.left = izq + 'px';
            tip.style.top = Math.max(arriba, margen) + 'px';
        }
    }

    // ---------- Calendario ----------
    var semanas = leerJSON('calendarioDatos') || [];
    var dias = {};
    semanas.forEach(function (s) { s.forEach(function (d) { if (d) dias[d.dia] = d; }); });
    var detalle = document.getElementById('calDetalle');
    var urlFactura = window.DASH_URL_FACTURA || '';

    function pintarDia(btn) {
        var d = dias[btn.getAttribute('data-dia')];
        if (!d || !detalle) return;
        document.querySelectorAll('.cal-day.is-selected').forEach(function (b) { b.classList.remove('is-selected'); });
        btn.classList.add('is-selected');
        detalle.textContent = '';
        detalle.appendChild(el('strong', '', d.dia + ' de ' + (window.DASH_NOMBRE_MES || '')));
        detalle.appendChild(document.createTextNode(' · Facturado ' + dinero(d.facturado)));
        if (!d.cobros.length) {
            detalle.appendChild(el('div', 'tip-pct', 'Sin cobros previstos para este día.'));
            return;
        }
        var ul = el('ul');
        d.cobros.forEach(function (c) {
            var li = el('li', c.vencida ? 'is-vencido' : '');
            var a = el('a', '', c.cliente + ' · ' + c.numero);
            a.href = urlFactura.replace(/0\/$/, c.id + '/');
            var izq = el('span');
            izq.appendChild(a);
            li.appendChild(izq);
            var estado = c.pagada ? 'Cobrada' : (c.vencida ? 'Vencida' : 'Pendiente');
            li.appendChild(el('span', '', dinero(c.monto) + ' · ' + estado));
            ul.appendChild(li);
        });
        detalle.appendChild(ul);
    }

    document.querySelectorAll('.cal-day').forEach(function (btn) {
        btn.addEventListener('click', function () { pintarDia(btn); });
        btn.addEventListener('mouseenter', function () { pintarDia(btn); });
    });
    var hoy = document.querySelector('.cal-day.is-hoy');
    if (hoy) pintarDia(hoy);
})();
