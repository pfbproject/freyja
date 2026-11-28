// Freyja — first start of a new install (administrator password + second backup),
// the certificate hint in "Server for my team", and "Install as an app".

async function checkFirstRun() {
  // true = the setup screen is showing, the normal sign-in waits
  try {
    const st = await api('/setup/state');
    if (!st.needed) return false;
    document.getElementById('login-box').style.display = 'none';
    document.getElementById('setup-box').style.display = '';
    document.getElementById('setup-here').style.display = st.here ? '' : 'none';
    document.getElementById('setup-elsewhere').style.display = st.here ? 'none' : '';
    if (st.here) {
      document.getElementById('setup-pwd').focus();
      try {
        const places = await api('/setup/places');
        document.getElementById('setup-places').innerHTML = places.map(p =>
          `<button class="act-btn small" title="${esc(p.path)}" data-path="${esc(p.path)}"
             onclick="document.getElementById('setup-dir2').value = this.dataset.path">${esc(p.name)}</button>`).join(' ');
      } catch (e) { /* the field still works */ }
    }
    return true;
  } catch (e) { return false; }
}

async function doSetup() {
  const pwd = document.getElementById('setup-pwd').value;
  if (pwd.length < 8) { setMsg('setup-msg', 'Choose a password of at least 8 characters.', 'err'); return; }
  if (pwd !== document.getElementById('setup-pwd2').value) {
    setMsg('setup-msg', 'The two passwords are not the same.', 'err'); return;
  }
  setMsg('setup-msg', 'Setting up…');
  try {
    const u = await api('/setup', 'POST', { password: pwd, dir2: document.getElementById('setup-dir2').value.trim() });
    document.getElementById('setup-pwd').value = '';
    document.getElementById('setup-pwd2').value = '';
    document.getElementById('setup-box').style.display = 'none';
    document.getElementById('login-box').style.display = '';
    adoptUser(u);
    showScreen('screen-welcome');
    checkBackupWarning();
    const companies = await checkCompaniesSetup();
    if (companies.length === 0 && can('TRD', 2)) openParameters();
  } catch (e) { setMsg('setup-msg', esc(e.message), 'err'); }
}


function showCertHint() {
  const el = document.getElementById('login-cert');
  if (el) el.style.display = location.protocol === 'https:' && !['localhost', '127.0.0.1'].includes(location.hostname) ? '' : 'none';
}

// ─── Install as an app (Edge / Chrome) ───
let _installPrompt = null;
window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  _installPrompt = e;
  const a = document.getElementById('install-app-link');
  if (a) a.style.display = '';
});
window.addEventListener('appinstalled', () => {
  const a = document.getElementById('install-app-link');
  if (a) a.style.display = 'none';
});

async function installAppHint() {
  if (_installPrompt) { _installPrompt.prompt(); _installPrompt = null; return; }
}

if ('serviceWorker' in navigator && (location.protocol === 'https:' || ['localhost', '127.0.0.1'].includes(location.hostname))) {
  navigator.serviceWorker.register('/sw.js').catch(() => { /* the app works without it */ });
}
