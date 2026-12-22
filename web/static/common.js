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

function toast(text) {
  $('toast').textContent = text; $('toast').hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => $('toast').hidden = true, 6000);
}

const ago = iso => {
  const min = Math.max(0, Math.floor((Date.now() - new Date(iso)) / 60000));
  if (min < 1) return 'just now';
  const [n, unit] = min < 60 ? [min, 'minute'] : min < 1440 ? [Math.floor(min / 60), 'hour'] : [Math.floor(min / 1440), 'day'];
  return `${n} ${unit}${n === 1 ? '' : 's'} ago`;
};

function updated(radio) {
  if (!radio.updated_at) return el('div', 'label', radio.playlist_url ? 'Not updated yet' : 'The playlist appears after the first song');
  const time = el('time', 'label', `Updated ${ago(radio.updated_at)}`);
  time.dateTime = radio.updated_at; time.title = new Date(radio.updated_at).toLocaleString('en-GB');
  return time;
}
