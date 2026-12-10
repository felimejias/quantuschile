(() => {
  const menu = document.querySelector('.qt-menu');
  if (menu) {
    menu.addEventListener('click', (event) => {
      if (event.target.closest('a')) menu.open = false;
    });
    document.addEventListener('click', (event) => {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    document.addEventListener('keydown', (event) => {
      if (menu.open && event.key === 'Escape') {
        menu.open = false;
        menu.querySelector('summary').focus();
      }
    });
  }

  const stage = document.querySelector('.qt-stage');
  const chapters = [...document.querySelectorAll('.qt-chapter')];
  if (!stage || !chapters.length) return;

  const canvas = stage.querySelector('.qt-glow');
  const phone = stage.querySelector('.qt-device');
  const screens = [...stage.querySelectorAll('[data-screen]')];
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const small = matchMedia('(max-width: 760px)');
  const format = new Intl.NumberFormat('es-CL', { useGrouping: true });
  const animated = new WeakSet();
  const ctx = canvas.getContext('2d');
  let frame = 0;
  let current = 0;
  let height = 0;
  let width = 0;
  let starts = [];

  function countUp(chapter) {
    const number = chapter.querySelector('[data-count]');
    if (!number || animated.has(number) || motion.matches) return;
    animated.add(number);
    const finalValue = Number(number.dataset.count);
    let start;
    function tick(time) {
      start ??= time;
      const t = Math.min(1, (time - start) / 970);
      const eased = 1 - (1 - t) ** 3;
      number.textContent = format.format(motion.matches ? finalValue : Math.round(finalValue * eased));
      if (t < 1 && !motion.matches) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  function light(progress, drop) {
    if (!ctx || !width || !height) return;
    ctx.clearRect(0, 0, width, height);
    const x = width * (small.matches ? .47 : .575);
    const y = height * (.63 + .13 * Math.sin(progress * 1.34)) + drop * .48;
    const spread = Math.min(width * .33, height * .7);
    const glow = ctx.createRadialGradient(x, y, 0, x, y, spread);
    glow.addColorStop(0, 'rgba(193,216,248,.49)');
    glow.addColorStop(.18, 'rgba(126,176,230,.27)');
    glow.addColorStop(.66, 'rgba(65,115,183,.08)');
    glow.addColorStop(1, 'rgba(65,115,183,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, width, height);

    const bend = Math.sin(progress * 1.54) * height * .17;
    const opening = Math.cos(progress * 1.21) * width * .064;
    const trail = ctx.createLinearGradient(x - spread, y + spread * .25, width * .94, 0);
    trail.addColorStop(0, 'rgba(106,158,222,0)');
    trail.addColorStop(.27, 'rgba(128,180,244,.19)');
    trail.addColorStop(.48, 'rgba(241,247,255,1)');
    trail.addColorStop(.64, 'rgba(150,195,248,.64)');
    trail.addColorStop(1, 'rgba(96,149,220,0)');

    ctx.save();
    ctx.globalCompositeOperation = 'screen';
    ctx.strokeStyle = trail;
    for (let i = 0; i < 44; i += 1) {
      const t = i / 43 - .5;
      const strand = Math.sin(i * 1.94 + progress) * height * .018;
      ctx.beginPath();
      ctx.moveTo(x - spread * 1.12 + t * opening, y + height * (.36 + .56 * t));
      ctx.bezierCurveTo(
        x - width * .23, y - height * (.11 + t * .4) + bend,
        x - width * .076 + t * width * .09, y + strand - height * (.04 + t * .08),
        x, y + strand * .23
      );
      ctx.bezierCurveTo(
        x + width * .09, y + height * (.11 + t * .35),
        x + width * .19 + opening, height * (.03 + .44 * t) + bend,
        width * 1.08, height * (-.19 + .66 * t) + bend * 1.5
      );
      ctx.lineWidth = i % 11 === 0 ? 1.35 : .57;
      ctx.globalAlpha = i % 7 === 0 ? .88 : .43 + .22 * Math.sin(i * 2.6);
      ctx.stroke();
    }
    ctx.restore();
  }

  function update() {
    frame = 0;
    if (motion.matches || !starts.length) return;
    const nav = stage.getBoundingClientRect().top;
    const sectionLine = small.matches ? Math.max(nav, 0) + height + 50 : window.innerHeight * .45;
    const position = window.scrollY + sectionLine;
    let next = 0;
    while (next + 1 < starts.length && position >= starts[next + 1]) next += 1;
    if (next !== current) {
      screens[current].classList.remove('is-current');
      screens[next].classList.add('is-current');
      current = next;
    }
    countUp(chapters[current]);

    const from = starts[next];
    const to = starts[next + 1] ?? from + chapters[next].offsetHeight;
    const ratio = Math.max(0, Math.min(1, (position - from) / (to - from)));
    const progress = next + ratio;
    const fall = Math.sin(progress * Math.PI * 2 - .95) * 25 + Math.sin(progress * 2.2) * 9;
    const lean = 9 + Math.sin(progress * 1.6) * 6;
    phone.style.setProperty('--drop', fall.toFixed(2) + 'px');
    phone.style.setProperty('--lean', lean.toFixed(2) + 'deg');
    light(progress, fall);
  }

  function schedule() {
    if (!frame && !motion.matches) frame = requestAnimationFrame(update);
  }

  function resize() {
    document.documentElement.classList.toggle('qt-enhanced', !motion.matches);
    if (motion.matches) return;
    const factor = Math.min(window.devicePixelRatio || 1, 1.6);
    width = stage.clientWidth;
    height = stage.clientHeight;
    canvas.width = Math.round(width * factor);
    canvas.height = Math.round(height * factor);
    if (ctx) ctx.setTransform(factor, 0, 0, factor, 0, 0);
    starts = chapters.map((chapter) => chapter.getBoundingClientRect().top + window.scrollY);
    schedule();
  }

  resize();
  addEventListener('scroll', schedule, { passive: true });
  addEventListener('resize', resize, { passive: true });
  motion.addEventListener('change', resize);
  if (document.fonts) document.fonts.ready.then(resize);
})();
