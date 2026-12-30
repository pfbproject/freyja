<?php
/* Freyja mailbox. One file on your website, between your visitors and Freyja.
 *
 *   visitors  ->  ?do=send            a quote request, kept here until Freyja collects it
 *   Freyja    ->  ?do=catalogue, pic  the models, options, prices and pictures you chose to show
 *   Freyja    ->  ?do=list, done      collects the requests, then they are deleted from here
 *
 * Only Freyja has the key: this file holds a fingerprint of it, never the key.
 * Needs PHP 7.4 or newer, and the right to write in its own folder. No database. */
const KEY_SHA256 = '';            // filled in by Freyja when you download the website files
const MAX_WAITING = 500;          // requests waiting at most
const MAX_PER_HOUR = 10;          // requests from one address in an hour

$box = __DIR__ . '/requests';
$pics = __DIR__ . '/pics';
function answer(int $code, array $a): void {
    http_response_code($code);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    echo json_encode($a, JSON_UNESCAPED_UNICODE);
    exit;
}
function body(int $max): string {
    $b = file_get_contents('php://input', false, null, 0, $max + 1);
    if ($b === false || strlen($b) > $max) answer(413, ['error' => 'too large']);
    return $b;
}
function save(string $file, string $data): void {        // written aside, then swapped: never a half file
    $tmp = $file . '.' . bin2hex(random_bytes(4)) . '.tmp';
    if (@file_put_contents($tmp, $data) !== strlen($data) || !@rename($tmp, $file)) { @unlink($tmp); answer(500, ['error' => 'this folder cannot be written']); }
}
function text($v, int $max): string { return is_string($v) ? mb_substr(trim(preg_replace('/[\x00-\x08\x0B\x0C\x0E-\x1F]/u', '', $v) ?? ''), 0, $max) : ''; }

$do = $_GET['do'] ?? '';
$post = $_SERVER['REQUEST_METHOD'] === 'POST';
if (!is_dir($box)) { @mkdir($box, 0700); @file_put_contents("$box/.htaccess", "Require all denied\n"); @file_put_contents("$box/index.php", '<?php http_response_code(404);'); }

/* ─── open to visitors ─── */
if ($do === 'send' && $post) {
    $in = json_decode(body(8192), true);
    if (!is_array($in)) answer(400, ['error' => 'not understood']);
    if (!empty($in['website'])) answer(200, ['ok' => true]);                     // the hidden field: a robot filled it in
    $name = text($in['name'] ?? '', 120); $mail = text($in['email'] ?? '', 200); $model = text($in['model'] ?? '', 40);
    if ($name === '' || $model === '' || !filter_var($mail, FILTER_VALIDATE_EMAIL)) answer(400, ['error' => 'name and email are needed']);
    $choices = [];
    foreach (is_array($in['choices'] ?? null) ? $in['choices'] : [] as $k => $v)
        if (count($choices) < 60 && preg_match('/^[A-Z0-9_.]{1,12}$/', (string)$k) && is_string($v) && preg_match('/^[A-Z0-9_.]{1,12}$/', $v)) $choices[$k] = $v;
    $lock = fopen("$box/lock.php", 'c'); flock($lock, LOCK_EX);
    if (count(glob("$box/r-*.php")) >= MAX_WAITING) answer(503, ['error' => 'full']);
    $who = hash_hmac('sha256', $_SERVER['REMOTE_ADDR'] ?? '', KEY_SHA256);       // a fingerprint, never the address itself
    $rate = json_decode(substr((string)@file_get_contents("$box/rate.php"), 14), true) ?: [];
    foreach ($rate as $w => $times) { $rate[$w] = array_values(array_filter($times, fn($t) => $t > time() - 3600)); if (!$rate[$w]) unset($rate[$w]); }
    if (count($rate[$who] ?? []) >= MAX_PER_HOUR) answer(429, ['error' => 'too many']);
    $rate[$who][] = time();
    save("$box/rate.php", '<?php exit; ?>' . json_encode($rate));
    $id = gmdate('YmdHis') . '-' . bin2hex(random_bytes(8));
    save("$box/r-$id.php", '<?php exit; ?>' . json_encode(['id' => $id, 'at' => gmdate('Y-m-d H:i:s'), 'model' => $model, 'choices' => (object)$choices,
        'price' => is_numeric($in['price_shown'] ?? null) ? round((float)$in['price_shown'], 2) : null, 'cur' => text($in['cur'] ?? '', 3),
        'name' => $name, 'email' => $mail, 'note' => text($in['note'] ?? '', 2000)], JSON_UNESCAPED_UNICODE));
    answer(200, ['ok' => true]);
}

/* ─── Freyja only ─── */
if (!preg_match('/^[0-9a-f]{64}$/', KEY_SHA256) || !hash_equals(KEY_SHA256, hash('sha256', $_SERVER['HTTP_X_FREYJA_KEY'] ?? ''))) {
    usleep(300000);
    answer(403, ['error' => 'key']);
}
if ($do === 'ping') answer(200, ['ok' => true, 'mailbox' => 1, 'writable' => is_writable(__DIR__) && is_writable($box)]);
if ($do === 'pics') answer(200, ['pics' => array_map('basename', glob("$pics/*.{png,webp,jpg}", GLOB_BRACE) ?: [])]);
if ($do === 'pic' && $post) {
    $n = $_GET['name'] ?? '';
    if (!preg_match('/^[0-9a-f]{20}\.(png|webp|jpg)$/', $n)) answer(400, ['error' => 'name']);
    if (!is_dir($pics)) @mkdir($pics, 0755);
    save("$pics/$n", body(4 * 1024 * 1024));
    answer(200, ['ok' => true]);
}
if ($do === 'catalogue' && $post) {
    $c = json_decode(body(4 * 1024 * 1024), true);
    if (!is_array($c) || !isset($c['models'])) answer(400, ['error' => 'not a catalogue']);
    save(__DIR__ . '/freyja-catalogue.js', 'window.FREYJA_CATALOGUE = ' . json_encode($c, JSON_UNESCAPED_UNICODE | JSON_HEX_TAG) . ";\n");
    answer(200, ['ok' => true]);
}
if ($do === 'list') {
    $out = [];
    foreach (array_slice(glob("$box/r-*.php") ?: [], 0, 200) as $f) { $r = json_decode(substr(file_get_contents($f), 14), true); if ($r) $out[] = $r; }
    answer(200, ['requests' => $out]);
}
if ($do === 'done' && $post) {
    foreach ((json_decode(body(65536), true)['ids'] ?? []) as $id)
        if (is_string($id) && preg_match('/^\d{14}-[0-9a-f]{16}$/', $id)) @unlink("$box/r-$id.php");
    answer(200, ['ok' => true]);
}
answer(404, ['error' => 'unknown']);
