const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let map = null;
let markers = null;
let dares = [];
let selection = false;

async function api(url, opts) {
  const response = await fetch(url, opts);
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) {
    const error = new Error(data.error || 'No se pudo completar la solicitud');
    error.status = response.status;
    throw error;
  }
  return data;
}
function post(url, data) {
  return api(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
}
function showError(error) { alert(error.message || 'No se pudo completar la operación'); }
function imageUploadMarkup(id) { return `<form id="image-upload" data-dare="${id}"><label for="photo-file">Subir imagen no explícita</label><input id="photo-file" type="file" accept="image/jpeg,image/png,image/webp" required><label for="photo-alt">Describe la imagen</label><input id="photo-alt" maxlength="160" required placeholder="Ej. Una pelota roja en el parque"><label><input id="photo-rules" type="checkbox" required> Confirmo que la foto no es explícita ni muestra información privada.</label><p class="hint">JPEG, PNG o WebP; máximo 4 MB. Se eliminan los metadatos y queda en revisión antes de publicarse.</p><button class="soft">Enviar imagen a revisión</button></form>`; }
function fileAsBase64(file) { return new Promise((resolve,reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = () => reject(new Error('No se pudo leer la imagen')); reader.readAsDataURL(file); }); }
async function uploadImage(dareId, file, altText, photoRulesAccepted) { if (!file || (file.type && !['image/jpeg','image/png','image/webp'].includes(file.type))) throw new Error('Elige una imagen JPEG, PNG o WebP.'); if (file.size > 4 * 1024 * 1024) throw new Error('La imagen debe pesar 4 MB o menos.'); return post(`/api/dares/${dareId}/media`, {image:await fileAsBase64(file),alt_text:altText,photo_rules_accepted:photoRulesAccepted}); }
function bindImageForm() { const form = $('#image-upload'); if (!form) return; form.onsubmit = async (event) => { event.preventDefault(); const button = form.querySelector('button'); button.disabled = true; try { await uploadImage(form.dataset.dare, $('#photo-file').files[0], $('#photo-alt').value, $('#photo-rules').checked); alert('Imagen enviada. Solo se publicará después de la revisión.'); await load(); await showDare(Number(form.dataset.dare)); } catch (error) { showError(error); button.disabled = false; } }; }
function shell(title, body) {
  const panel = $('#panel');
  panel.classList.remove('hidden');
  panel.innerHTML = `<div class="top"><h2>${title}</h2><button class="close" aria-label="Cerrar">✕</button></div>${body}`;
  panel.querySelector('.close').onclick = closePanel;
}
function closePanel() { $('#panel').classList.add('hidden'); selection = false; }
function showInvite(message = '') {
  document.body.classList.add('locked');
  $('#notice').classList.add('hidden');
  shell('Beta cerrada', `<p>El acceso es solo por invitación de un solo uso.</p><form id="invite-form"><label for="invite-code">Código de invitación</label><input id="invite-code" autocomplete="one-time-code" maxlength="128" required placeholder="Pega aquí tu código"><button class="primary">Entrar a la beta</button><p class="hint" id="invite-error">${esc(message)}</p></form>`);
  $('#invite-form').onsubmit = async (event) => {
    event.preventDefault();
    const button = $('#invite-form button');
    button.disabled = true;
    $('#invite-error').textContent = '';
    try {
      await post('/api/invite/redeem', {code:$('#invite-code').value.trim()});
      document.body.classList.remove('locked');
      closePanel();
      await load();
      $('#notice').classList.remove('hidden');
    } catch (error) {
      $('#invite-error').textContent = error.message;
      button.disabled = false;
    }
  };
}
function initMap() {
  if (map) return;
  map = L.map('map', {zoomControl:false}).setView([31.6904,-106.4245],12);
  L.control.zoom({position:'bottomright'}).addTo(map);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom:19,
    attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
  }).addTo(map);
  markers = L.layerGroup().addTo(map);
  map.on('click', (event) => {
    if (selection && $('#latitude') && $('#longitude')) {
      $('#latitude').value = event.latlng.lat.toFixed(6);
      $('#longitude').value = event.latlng.lng.toFixed(6);
    }
  });
}
async function load() {
  dares = await api('/api/dares');
  document.body.classList.remove('locked');
  initMap();
  markers.clearLayers();
  for (const dare of dares) {
    const icon = L.divIcon({className:'', html:'<div class="map-pin">⚡</div>', iconSize:[38,38], iconAnchor:[19,38]});
    L.marker([dare.latitude,dare.longitude], {icon,alt:dare.title}).addTo(markers).on('click', () => showDare(dare.id));
  }
}
async function showDare(id) {
  try {
    const current = dares.find((item) => item.id === id);
    if (!current) return;
    const comments = await api(`/api/dares/${id}/comments`);
    const photos = current.images?.length ? `<div class="photos">${current.images.map((photo)=>`<figure><img class="challenge-photo" src="/media/${photo.id}" alt="${esc(photo.alt_text)}" loading="lazy"><figcaption>${esc(photo.alt_text)}</figcaption></figure>`).join('')}</div>` : '';
    shell(esc(current.title), `<span class="pill">⚡ RETO CERCANO</span><p>${esc(current.description)}</p>${photos}<p class="meta">📍 ${esc(current.location)}<br>👥 ${current.joined} / ${current.capacity} participantes</p><button class="primary" id="join">${current.mine?'Cancelar participación':'Unirme al reto'}</button> <button class="soft" id="report-toggle">Reportar</button>${current.can_upload ? imageUploadMarkup(id) : ''}<div class="comments"><strong>Comentarios</strong><div>${comments.length?comments.map((comment)=>`<div class="comment">${esc(comment.text)}</div>`).join(''):'<p class="hint">Todavía no hay comentarios.</p>'}</div><form id="comment"><label for="ct">Tu comentario</label><textarea id="ct" maxlength="300" required></textarea><button class="soft">Enviar a revisión</button></form><form id="report-form" class="hidden"><label for="reason">Motivo del reporte</label><select id="reason" required><option value="unsafe">Reto peligroso</option><option value="harassment">Acoso</option><option value="illegal">Actividad ilegal</option><option value="spam">Spam</option><option value="other">Otro</option></select><button class="soft">Enviar reporte</button></form></div>`);
    bindImageForm();
    $('#report-toggle').onclick = () => $('#report-form').classList.toggle('hidden');
    $('#report-form').onsubmit = async (event) => {
      event.preventDefault();
      try { await post(`/api/dares/${id}/report`, {reason:$('#reason').value}); alert('Gracias. El reporte se envió al equipo de revisión.'); $('#report-form').classList.add('hidden'); }
      catch (error) { showError(error); }
    };
    $('#join').onclick = async () => { try { await post(`/api/dares/${id}/join`, {}); await load(); await showDare(id); } catch (error) { showError(error); } };
    $('#comment').onsubmit = async (event) => {
      event.preventDefault();
      try { await post(`/api/dares/${id}/comment`, {text:$('#ct').value}); alert('Tu comentario quedó pendiente de revisión.'); await showDare(id); }
      catch (error) { showError(error); }
    };
  } catch (error) { if (error.status === 401 || error.status === 403) showInvite('Tu invitación venció. Solicita una nueva.'); else showError(error); }
}
function createForm(latlng) {
  const position = latlng || map.getCenter();
  shell('Crear un reto', `<p class="hint">El marcador público tendrá precisión aproximada de 100 m si se aprueba. El nombre del lugar será público. No incluyas domicilios privados ni datos personales.</p><form id="form"><label for="title">Nombre</label><input id="title" maxlength="100" required placeholder="Ej. Partida de ajedrez"><label for="description">Descripción</label><textarea id="description" maxlength="500" required placeholder="Cuenta de qué trata"></textarea><label for="location">Lugar de encuentro</label><input id="location" maxlength="150" required placeholder="Ej. Parque central"><div class="row"><div><label for="latitude">Latitud</label><input id="latitude" type="number" step="any" min="-90" max="90" required value="${position.lat.toFixed(6)}"></div><div><label for="longitude">Longitud</label><input id="longitude" type="number" step="any" min="-180" max="180" required value="${position.lng.toFixed(6)}"></div></div><label for="capacity">Cupo</label><input id="capacity" type="number" min="2" max="100" value="4" required><label for="photo-file">Foto opcional (no explícita)</label><input id="photo-file" type="file" accept="image/jpeg,image/png,image/webp"><label for="photo-alt">Descripción de la foto</label><input id="photo-alt" maxlength="160" placeholder="Ej. Una pelota roja en el parque"><label><input id="photo-rules" type="checkbox"> Confirmo que la foto no es explícita ni muestra información privada.</label><p class="hint">JPEG, PNG o WebP, hasta 4 MB. Se eliminan metadatos y la foto queda pendiente de revisión manual. No se admiten videos.</p><label><input id="safety-rules" type="checkbox" required> Confirmo que el reto no propone peligro, acoso, ilegalidad ni entrar a propiedad privada. Entiendo que ubicación y contenido podrán ser públicos al aprobarse.</label><p class="hint">Esta beta no tiene premios ni pagos. Los retos y las fotos no se publican hasta que el equipo los revise.</p><button class="primary">Enviar a revisión</button></form>`);
  selection = true;
  $('#form').onsubmit = async (event) => {
    event.preventDefault();
    try {
      const data = {title:$('#title').value,description:$('#description').value,location:$('#location').value,latitude:$('#latitude').value,longitude:$('#longitude').value,capacity:$('#capacity').value,rules_accepted:$('#safety-rules').checked};
      const file = $('#photo-file').files[0];
      if (file && (!$('#photo-rules').checked || !$('#photo-alt').value.trim())) throw new Error('Describe la foto y confirma que no es explícita ni muestra datos privados.');
      const result = await post('/api/dares', data);
      selection = false;
      let photoNotice = '';
      if (file) {
        try { await uploadImage(result.id, file, $('#photo-alt').value.trim(), $('#photo-rules').checked); photoNotice = '<p>La foto también quedó pendiente de revisión.</p>'; }
        catch (error) { photoNotice = `<p>El reto se envió, pero la foto no se adjuntó: ${esc(error.message)}. Puedes intentar subirla desde el reto cuando quede aprobado.</p>`; }
      }
      shell('Enviado a revisión', `<p>El reto quedó pendiente y no aparecerá en el mapa hasta que el equipo lo revise.</p>${photoNotice}`);
      await load();
      map.setView([+data.latitude,+data.longitude],15);
      return result;
    } catch (error) { showError(error); }
  };
}
$('#create').onclick = () => { if (!map) return; $('#notice').classList.add('hidden'); createForm(); };
$('#explore').onclick = () => $('#notice').classList.add('hidden');
$('#locate').onclick = () => {
  if (!map) return;
  if (!navigator.geolocation) return alert('Geolocalización no disponible');
  navigator.geolocation.getCurrentPosition((position) => map.setView([position.coords.latitude,position.coords.longitude],14), () => alert('No se pudo obtener tu ubicación. Activa el permiso o mueve el mapa.'));
};
load().catch((error) => { if (error.status === 401 || error.status === 403) showInvite(); else showError(error); });
