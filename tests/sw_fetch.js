// Runs sw.js with stubbed browser APIs and checks which requests bypass the HTTP cache.
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');

const calls = [];
const handlers = {};
const response = { ok: true, clone() { return this; }, headers: { get: () => null } };
const self = {
  location: { hostname: 'blog.test', protocol: 'https:' },
  addEventListener: (type, fn) => { handlers[type] = fn; },
  clients: { matchAll: async () => [], claim: async () => {} },
};
const context = {
  self, URL, Date, Promise, setTimeout: () => {}, console: { log() {} },
  Response: { redirect: () => response },
  caches: { match: async () => undefined, open: async () => ({ put() {} }), keys: async () => [] },
  fetch: async (url, init) => { calls.push([String(url.url || url), init]); return response; },
};
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), context);

const request = (path, accept) => {
  calls.length = 0;
  handlers.fetch({
    request: { url: 'https://blog.test' + path, method: 'GET', mode: 'no-cors', headers: { get: () => accept } },
    respondWith() {}, waitUntil() {},
  });
  return calls[0];
};

// Images: plain URL, revalidated with the server, so an unchanged file costs a 304.
for (const path of ['/a.jpg', '/a.JPG', '/a.webp', '/a.png?v=1', '/a.svg']) {
  const [url, init] = request(path, 'image/*');
  assert.strictEqual(url, 'https://blog.test' + path);
  assert.strictEqual(init.cache, 'no-cache');
}
// Pages and scripts keep the old behaviour.
for (const path of ['/', '/js/a.js']) {
  const [url, init] = request(path, '*/*');
  assert.match(url, /cache-bust=/);
  assert.strictEqual(init.cache, 'no-store');
}
