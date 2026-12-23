/* Gráficos dos dashboards (Chart.js). Cores lidas das variáveis CSS para funcionar em modo claro/escuro. */
(function () {
  var eur = new Intl.NumberFormat('pt-PT', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
  var eur2 = new Intl.NumberFormat('pt-PT', { style: 'currency', currency: 'EUR' });
  var charts = [];

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  function baseOptions(showLegend) {
    var axis = css('--axis'), grid = css('--grid');
    return {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: showLegend, position: 'top', align: 'start',
          labels: { color: axis, usePointStyle: true, pointStyle: 'rectRounded', boxWidth: 10, boxHeight: 10 } },
        tooltip: { callbacks: { label: function (c) { return ' ' + c.dataset.label + ': ' + eur2.format(c.parsed.y); } } }
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: axis }, border: { color: grid } },
        y: { grid: { color: grid }, border: { display: false },
          ticks: { color: axis, callback: function (v) { return eur.format(v); }, maxTicksLimit: 6 } }
      }
    };
  }

  function build() {
    charts.forEach(function (c) { c.destroy(); });
    charts = [];
    var s1 = css('--series-1'), s2 = css('--series-2'), surface = css('--app-card');

    document.querySelectorAll('canvas[data-chart="receitas-despesas"]').forEach(function (el) {
      var d = JSON.parse(el.dataset.serie);
      charts.push(new Chart(el, {
        type: 'bar',
        data: { labels: d.labels, datasets: [
          { label: 'Recebido', data: d.receitas, backgroundColor: s1, borderRadius: 4, borderSkipped: 'bottom',
            borderColor: surface, borderWidth: { right: 1, left: 1 }, maxBarThickness: 22 },
          { label: 'Despesas pagas', data: d.despesas, backgroundColor: s2, borderRadius: 4, borderSkipped: 'bottom',
            borderColor: surface, borderWidth: { right: 1, left: 1 }, maxBarThickness: 22 }
        ] },
        options: baseOptions(true)
      }));
    });

    document.querySelectorAll('canvas[data-chart="saldo"]').forEach(function (el) {
      var d = JSON.parse(el.dataset.serie);
      var opts = baseOptions(false);
      opts.scales.y.beginAtZero = false;
      charts.push(new Chart(el, {
        type: 'line',
        data: { labels: d.labels, datasets: [{ label: 'Saldo em caixa', data: d.saldo, borderColor: s1, borderWidth: 2,
          backgroundColor: s1 + '22', fill: true, tension: 0.3, pointRadius: 0, pointHoverRadius: 5,
          pointHoverBorderColor: surface, pointHoverBorderWidth: 2, pointBackgroundColor: s1 }] },
        options: opts
      }));
    });
  }

  document.addEventListener('DOMContentLoaded', build);
  document.addEventListener('tema', build);
})();
