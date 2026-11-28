// Freyja — backups (Parameters > General) and the warning on the welcome screen
// when no second place is set.

async function loadBackupTab() {
  const box = document.getElementById('bak-status');
  if (!box) return;
  const edit = can('SET', 2);
  document.getElementById('bak-dir2').readOnly = !edit;
  document.getElementById('bak-save').style.display = edit ? '' : 'none';
  document.getElementById('bak-now').style.display = edit ? '' : 'none';
  try {
    const s = await api('/backup/status');
    document.getElementById('bak-dir2').value = s.dir2 || '';
    const parts = [`Last copy on this computer: <b>${esc(s.last_local || 'none yet')}</b> (${s.count_local} kept in ${esc(s.dir1)})`];
    if (!s.dir2) parts.push('<span style="color:#c1560e;"><b>No second place set.</b></span>');
    else if (!s.dir2_ok) parts.push(`<span style="color:#c1560e;"><b>The second folder cannot be found:</b> ${esc(s.dir2)}</span>`);
    else parts.push(`Last copy to the second place: <b>${esc(s.last_second ? s.last_second.replace('T', ' ') : 'not since the last start')}</b>`);
    if (s.error) parts.push(`<span style="color:#b00020;">Last error: ${esc(s.error)}</span>`);
    box.innerHTML = parts.join('<br>');
  } catch (e) { box.textContent = e.message; }
  const pl = document.getElementById('bak-places');
  pl.innerHTML = '';
  if (!edit) return;
  try {
    const places = await api('/backup/places');
    pl.innerHTML = places.length
      ? 'Found on this computer: ' + places.map(p =>
          `<button class="act-btn small" title="${esc(p.path)}" onclick="pickBackupPlace(this)" data-path="${esc(p.path)}">${esc(p.name)}</button>`).join(' ')
      : '<span class="hint">No OneDrive, Google Drive or Dropbox folder found on this computer — type any folder (a USB disk, a network share…).</span>';
  } catch (e) { /* the field still works */ }
}

function pickBackupPlace(btn) {
  document.getElementById('bak-dir2').value = btn.dataset.path;
}

async function saveBackupFolder() {
  try {
    const s = await api('/backup/settings', 'PUT', { dir2: document.getElementById('bak-dir2').value });
    setMsg('bak-msg', s.dir2 ? 'Saved — a first copy is already in “Freyja backups”.' : 'Second place removed.', 'ok');
    loadBackupTab();
    checkBackupWarning();
  } catch (e) { setMsg('bak-msg', esc(e.message), 'err'); }
}

async function backupNow() {
  try {
    await api('/backup/now', 'POST');
    setMsg('bak-msg', 'Backup done.', 'ok');
    loadBackupTab();
  } catch (e) { setMsg('bak-msg', esc(e.message), 'err'); }
}

async function checkBackupWarning() {
  const el = document.getElementById('no-backup-msg');
  if (!el) return;
  if (!can('SET', 2)) { el.style.display = 'none'; return; }
  try {
    const s = await api('/backup/status');
    el.style.display = (s.dir2 && s.dir2_ok) ? 'none' : '';
  } catch (e) { el.style.display = 'none'; }
}
