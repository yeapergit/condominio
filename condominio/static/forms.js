/* Formulário de despesas: mostra os campos de contadores só do grupo escolhido. */
(function () {
  function atualizar(select) {
    var form = select.form;
    var gid = select.value;
    var bloco = form.querySelector('.js-grupo-campos');
    if (bloco) bloco.hidden = !gid;
    form.querySelectorAll('.js-contador').forEach(function (el) {
      var visivel = el.dataset.grupo === gid;
      el.hidden = !visivel;
      el.querySelectorAll('input').forEach(function (i) { i.disabled = !visivel; });
    });
  }
  document.querySelectorAll('select.js-grupo').forEach(function (s) {
    atualizar(s);
    s.addEventListener('change', function () { atualizar(s); });
  });
})();

/* Utilizadores: esconde a palavra-passe quando o acesso é por link. */
(function () {
  document.querySelectorAll('.js-acesso').forEach(function (bloco) {
    var form = bloco.closest('form');
    var campo = form.querySelector('.js-campo-password');
    function atualizar() {
      var link = form.querySelector('input[name="acesso"]:checked');
      if (campo) campo.hidden = link && link.value === 'link';
    }
    bloco.querySelectorAll('input[name="acesso"]').forEach(function (r) { r.addEventListener('change', atualizar); });
    atualizar();
  });
})();

/* Botão copiar. */
document.querySelectorAll('.js-copiar').forEach(function (b) {
  b.addEventListener('click', function () {
    var el = document.getElementById(b.dataset.alvo);
    navigator.clipboard.writeText(el.value).then(function () {
      b.innerHTML = '<i class="bi bi-check2 me-1"></i>Copiado';
    }, function () { el.select(); });
  });
});
