// Freyja — startup
// Loaded last: check the version, sign in, then open the app.

// Bumped with the backend. If the two disagree the browser is running files
// from before an update, so it asks for a reload rather than misbehaving.
const UI_VERSION = '1.0.0';

async function checkVersion() {
  try {
    const v = await api('/version');
    document.getElementById('login-version-no').textContent = 'v' + v.version;
    document.getElementById('gen-version-no').value = 'v' + v.version;
    if (v.version !== UI_VERSION) {
      setMsg('login-msg',
        `This page is v${UI_VERSION} but the server is v${v.version} — reload (Ctrl+F5) to pick up the update.`,
        'warn');
    }
  } catch (e) { /* the version line simply stays blank */ }
}

(async function boot() {
  await checkVersion();
  showCertHint();
  if (!(await resumeSession())) {
    showScreen('screen-login');
    if (await checkFirstRun()) return;
    document.getElementById('login-code').focus();
    return;
  }
  if (ME.fchg) { showScreen('screen-welcome'); openMyAccount(); return; }
  showScreen('screen-welcome');
  checkBackupWarning();
  const companies = await checkCompaniesSetup();
  if (companies.length === 0 && can('TRD', 2)) openParameters();
})();
