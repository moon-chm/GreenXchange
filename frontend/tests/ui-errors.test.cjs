const assert = require('node:assert/strict');
const fs = require('node:fs');
const Module = require('node:module');
const path = require('node:path');
const ts = require('typescript');
const test = require('node:test');
function load(relative) {
  const filename = path.resolve(__dirname, '..', relative);
  const mod = new Module(filename, module);
  mod.filename = filename;
  mod.paths = module.paths;
  mod._compile(ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS }
  }).outputText, filename);
  return mod.exports;
}
const { validatePhoto, MAX_PHOTO_BYTES } = load('src/lib/photos.ts');
const { extractErrorMessage, safeExternalUrl, escapeHtml } = load('src/lib/utils.ts');
test('photos reject empty, oversized and unsupported files', () => {
  assert.ok(validatePhoto({ size: 0, type: 'image/jpeg' }));
  assert.ok(validatePhoto({ size: MAX_PHOTO_BYTES + 1, type: 'image/jpeg' }));
  assert.ok(validatePhoto({ size: 100, type: 'image/svg+xml' }));
  for (const type of ['image/jpeg', 'image/png', 'image/webp']) {
    assert.equal(validatePhoto({ size: MAX_PHOTO_BYTES, type }), null);
  }
});
test('network and timeout errors give actionable guidance', () => {
  assert.match(extractErrorMessage({ code: 'ERR_NETWORK' }), /connection/);
  assert.match(extractErrorMessage({ code: 'ECONNABORTED' }), /whether it completed/);
  assert.match(extractErrorMessage({ response: { status: 429 } }), /wait/);
});
test('server errors do not expose internal details', () => {
  assert.equal(extractErrorMessage({ response: { status: 500, data: { detail: 'database credentials' } } }, 'Try again'), 'Try again');
  assert.equal(extractErrorMessage({ response: { data: { detail: { secret: 'internal' } } } }, 'Try again'), 'Try again');
});
test('validation errors preserve useful field guidance and tolerate malformed items', () => {
  assert.equal(extractErrorMessage({ response: { status: 422, data: { detail: [null, {loc:['body','email'],msg:'Invalid email'}] } } }), 'email: Invalid email');
  assert.equal(extractErrorMessage(null, 'Fallback'), 'Fallback');
  assert.equal(extractErrorMessage({ response: { status: 400, data: { detail: 'Photo too small' } } }), 'Photo too small');
});

const { rankingScore, coordinates } = load('src/lib/recommendations.ts');
test('recommendation rankings preserve zero and scale fractional model output', () => {
  assert.equal(rankingScore(0), 0);
  assert.equal(rankingScore(0.735), 74);
  assert.equal(rankingScore(undefined), null);
  assert.equal(rankingScore(NaN), null);
});
test('recommendations require explicit finite coordinates and accept equator/prime meridian', () => {
  assert.equal(coordinates('', ''), null);
  assert.equal(coordinates('91', '0'), null);
  assert.equal(coordinates('0', '181'), null);
  assert.equal(coordinates('Infinity', '0'), null);
  assert.deepEqual(coordinates('0', '0'), {lat: 0, lng: 0});
  assert.deepEqual(coordinates('-90', '-180'), {lat: -90, lng: -180});
});
test('only normal web links are allowed for external news links', () => {
  assert.equal(safeExternalUrl('https://example.com/a?b=1'), 'https://example.com/a?b=1');
  assert.equal(safeExternalUrl('javascript:alert(1)'), null);
  assert.equal(safeExternalUrl('data:text/html,<script>1</script>'), null);
  assert.equal(safeExternalUrl('not a url'), null);
  assert.equal(safeExternalUrl(undefined), null);
});
test('user text is escaped before going into map marker HTML', () => {
  assert.equal(escapeHtml('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;');
  assert.equal(escapeHtml(`"Tom" & 'Jo'`), '&quot;Tom&quot; &amp; &#39;Jo&#39;');
  assert.equal(escapeHtml(null), '');
});
