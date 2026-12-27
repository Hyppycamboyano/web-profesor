/* Menú de navegación accesible: menú móvil y desplegables con teclado, táctil y ratón. */
document.documentElement.classList.add('js');
(function () {
  var menu = document.querySelector('.menu');
  var menuBtn = menu && menu.querySelector('.menu-toggle');
  var toggles = document.querySelectorAll('.menu .submenu-toggle');

  function cerrarSubmenus(excepto) {
    document.querySelectorAll('.menu .desplegable.abierto').forEach(function (li) {
      if (li === excepto) return;
      li.classList.remove('abierto');
      var b = li.querySelector('.submenu-toggle');
      if (b) b.setAttribute('aria-expanded', 'false');
    });
  }

  function cerrarMenu(enfocar) {
    if (!menu || !menu.classList.contains('abierto')) return;
    menu.classList.remove('abierto');
    cerrarSubmenus(null);
    if (menuBtn) {
      menuBtn.setAttribute('aria-expanded', 'false');
      if (enfocar) menuBtn.focus();
    }
  }

  if (menuBtn && menu) {
    menuBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      var abrir = !menu.classList.contains('abierto');
      menu.classList.toggle('abierto', abrir);
      menuBtn.setAttribute('aria-expanded', abrir ? 'true' : 'false');
      if (!abrir) cerrarSubmenus(null);
    });
  }

  toggles.forEach(function (btn) {
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      e.stopPropagation();
      var li = btn.closest('.desplegable');
      var abrir = !li.classList.contains('abierto');
      cerrarSubmenus(li);
      li.classList.toggle('abierto', abrir);
      btn.setAttribute('aria-expanded', abrir ? 'true' : 'false');
    });
  });

  document.addEventListener('click', function (e) {
    if (!e.target.closest || !e.target.closest('.menu')) {
      cerrarSubmenus(null);
      cerrarMenu(false);
    }
  });

  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape' && e.key !== 'Esc') return;
    var abierto = document.querySelector('.menu .desplegable.abierto');
    if (abierto) {
      var b = abierto.querySelector('.submenu-toggle');
      cerrarSubmenus(null);
      if (b) b.focus();
      return;
    }
    cerrarMenu(true);
  });

  document.querySelectorAll('.menu .desplegable').forEach(function (li) {
    li.addEventListener('focusout', function (e) {
      if (!li.contains(e.relatedTarget)) {
        li.classList.remove('abierto');
        var b = li.querySelector('.submenu-toggle');
        if (b) b.setAttribute('aria-expanded', 'false');
      }
    });
  });

  /* Si la ventana pasa a escritorio, el menú móvil deja de estar abierto. */
  if (window.matchMedia) {
    var mq = window.matchMedia('(max-width: 700px)');
    var ajustar = function (e) { if (!e.matches) cerrarMenu(false); };
    if (mq.addEventListener) mq.addEventListener('change', ajustar);
    else if (mq.addListener) mq.addListener(ajustar);
  }
})();
