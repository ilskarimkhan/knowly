/* Include in the separately built frontend. Keep tokens in memory, never URL/localStorage. */
window.addEventListener('pywebviewready', async () => {
  const session = await window.pywebview.api.bootstrap();
  if (!session) return;
  window.knowly = Object.freeze({
    apiUrl: session.api_url,
    userId: session.user_id,
    async request(path, options = {}) {
      if (!path.startsWith('/api/')) throw new Error('Expected a Knowly API path');
      const headers = new Headers(options.headers);
      headers.set('Authorization', `Bearer ${session.access_token}`);
      return fetch(session.api_url + path, {...options, headers, redirect: 'error'});
    },
    fullscreen: () => window.pywebview.api.fullscreen()
  });
  window.dispatchEvent(new Event('knowlyready'));
  const status = document.getElementById('status');
  if (status) {
    try {
      const response = await window.knowly.request('/api/capabilities');
      const data = await response.json();
      status.textContent = `Режим: ${data.mode}. База: ${data.database}.`;
    } catch { status.textContent = 'Локальный API недоступен.'; }
  }
  const fullscreen = document.getElementById('fullscreen');
  if (fullscreen) fullscreen.onclick = window.knowly.fullscreen;
});
