// Freyja — "Rate Freyja": 5 stars + a comment, sent to PFB Project.
// The browser posts straight to the Netlify form "freyja-rating" on
// pfb-project.com (the Freyja server itself sends nothing anywhere).
// Only the stars, the comment, the optional e-mail and the version leave.

const RATE_URL = 'https://pfb-project.com/';
const RATE_FORM = 'freyja-rating';
let rateStars = 0;

function openRating() {
  rateStars = 0;
  drawStars();
  document.getElementById('rate-comment').value = '';
  document.getElementById('rate-mail').value = '';
  document.getElementById('rate-send').disabled = false;
  setMsg('rate-msg', '');
  document.getElementById('rating-modal').classList.add('active');
}

function closeRating() { document.getElementById('rating-modal').classList.remove('active'); }

function drawStars() {
  document.querySelectorAll('#rate-stars button').forEach(b =>
    b.classList.toggle('on', Number(b.dataset.n) <= rateStars));
}

document.addEventListener('click', e => {
  const b = e.target.closest('#rate-stars button');
  if (!b) return;
  rateStars = Number(b.dataset.n);
  drawStars();
});

async function sendRating() {
  if (!rateStars) { setMsg('rate-msg', 'Click the stars first (1 to 5).', 'err'); return; }
  const version = (document.getElementById('gen-version-no').value || '').replace(/^v/, '');
  const body = new URLSearchParams({
    'form-name': RATE_FORM,
    stars: String(rateStars),
    comment: document.getElementById('rate-comment').value.trim(),
    email: document.getElementById('rate-mail').value.trim(),
    version,
  });
  document.getElementById('rate-send').disabled = true;
  try {
    // no-cors: a plain form post the browser allows to another site; the answer cannot be read,
    // so a network failure is the only error we can see.
    await fetch(RATE_URL, { method: 'POST', mode: 'no-cors', body,
                            headers: { 'Content-Type': 'application/x-www-form-urlencoded' } });
    setMsg('rate-msg', 'Thank you — sent.', 'ok');
    setTimeout(closeRating, 1500);
  } catch (e) {
    document.getElementById('rate-send').disabled = false;
    setMsg('rate-msg', 'This computer cannot reach pfb-project.com right now — try again later. Your text is kept until you close this box.', 'warn');
  }
}
