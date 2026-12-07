const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../static/subscription.js'), 'utf8');
const context = {esc: String};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('  function collectionDisplayName('), source.indexOf('  function ledgerHTML(')), context);
for (const trigger of ['manual', 'schedule']) {
  for (const [action, label] of Object.entries({generate_title:'生成标题', generate_cover_title:'生成封面提示词', generate_cover:'生成封面'})) {
    const html = context.ledgerBusinessHTML({refType:'task', businessContext:{source:'script', action, trigger}});
    assert.ok(html.includes('脚本 · ' + label), html);
    assert.ok(!html.includes('生成封面标题'), html);
  }
}
console.log('PASS: manual and scheduled script ledger labels');
