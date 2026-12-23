const $ = id => document.getElementById(id);
const el = (tag, cls, ...kids) => { const e = document.createElement(tag); if (cls) e.className = cls; e.append(...kids); return e; };

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  } catch { throw Error('No connection to the server. If this keeps happening, reload the page to log in again.'); }
  if (r.status === 401) { location.reload(); throw Error('Your login has expired.'); }
  // An expired login gives a login page or a refusal instead of JSON
  if (!(r.headers.get('Content-Type') || '').includes('json')) {
    if (r.redirected) location.reload();
    throw Error(`Something went wrong on the server (${r.status}).`);
  }
  const data = await r.json();
  if (!r.ok) throw Error(data.error);
  return data;
}

// Two colours each, for as long as there is no cover
const COLOURS = [['#c2452d', '#f2b84b'], ['#2d4fc2', '#e9a0c4'], ['#f5a623', '#4a1d6b'], ['#7fae8c', '#32241c'], ['#e8c9b0', '#b3264a'], ['#1f7a8c', '#f4d35e'], ['#8c4a6b', '#f0a58f'], ['#3b2f63', '#6fc2b4']];

function cover(image, song, lazy) {
  let n = 0;
  for (const c of song) n = (n * 31 + c.codePointAt(0)) >>> 0;
  const [back, dot] = COLOURS[n % COLOURS.length], box = el('span', 'cover');
  box.style.background = `radial-gradient(circle at ${30 + (n >>> 4) % 4 * 12}% 60%, ${dot} 37.5%, ${back} 38.5%)`;
  if (image) {
    const img = el('img'); img.alt = ''; if (lazy) img.loading = 'lazy';
    img.onload = () => img.classList.add('loaded'); img.onerror = () => img.remove();
    img.src = image; box.append(img);
  }
  return box;
}

function toast(text) {
  $('toast').textContent = text; $('toast').hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => $('toast').hidden = true, 6000);
}

const ago = iso => {
  const min = Math.max(0, Math.floor((Date.now() - new Date(iso)) / 60000));
  if (min < 1) return 'just now';
  const [n, unit] = min < 60 ? [min, 'minute'] : min < 1440 ? [Math.floor(min / 60), 'hour'] : min < 1440 * 60 ? [Math.floor(min / 1440), 'day'] : [Math.floor(min / 1440 / 30.4), 'month'];
  return `${n} ${unit}${n === 1 ? '' : 's'} ago`;
};

const updated = radio => {
  if (!radio.updated_at) return el('div', 'when', 'Gets its playlist with the first song');
  const time = el('time', 'when', `Updated ${ago(radio.updated_at)}`);
  time.dateTime = radio.updated_at; time.title = new Date(radio.updated_at).toLocaleString('en-GB');
  return time;
};

function playlistLink(radio, text, cls) {
  const link = el('a', cls, text); link.href = radio.playlist_url; link.target = '_blank'; link.rel = 'noopener';
  if (text !== radio.name) link.setAttribute('aria-label', `${text}: ${radio.name}`);
  return link;
}

{ // Follows the device until you choose
  const root = document.documentElement, system = matchMedia('(prefers-color-scheme: dark)');
  const dark = () => root.dataset.theme ? root.dataset.theme === 'dark' : system.matches;
  const show = () => $('theme').textContent = dark() ? 'Light mode' : 'Dark mode';
  $('theme').onclick = () => {
    root.dataset.theme = dark() ? 'light' : 'dark';
    try { localStorage.theme = root.dataset.theme; } catch {}
    show();
  };
  system.addEventListener('change', show); show();
}
