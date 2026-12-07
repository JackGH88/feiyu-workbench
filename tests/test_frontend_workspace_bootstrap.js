import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const start = source.indexOf('\n}', source.indexOf('async function bootstrapWorkspace()')) + 2;
const end = source.indexOf('// Save existing editor drafts', start);
const startup = source.slice(start, end);

// Deferred app.js executes while readyState is interactive, before later modules.
for (const readyState of ['loading', 'interactive', 'complete']) {
  let calls = 0;
  let review;
  let received;
  let listener;
  let once;
  const sandbox = {
    document: {
      readyState,
      addEventListener(name, fn, options) {
        assert.equal(name, 'DOMContentLoaded');
        listener = fn;
        once = options.once;
      },
    },
    bootstrapWorkspace() { calls++; review?.onAccountChange('saved-account'); },
  };
  if (readyState === 'complete') review = { onAccountChange: id => { received = id; } };
  vm.runInNewContext(startup, sandbox);
  if (readyState !== 'complete') {
    assert.equal(calls, 0, '账号恢复不能先于后续 defer 模块初始化');
    review = { onAccountChange: id => { received = id; } };
    assert.equal(once, true);
    listener();
  }
  assert.equal(calls, 1);
  assert.equal(received, 'saved-account');
}
console.log('workspace bootstrap: deferred modules receive restored account before first render');
