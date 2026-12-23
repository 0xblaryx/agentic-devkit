const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {test, before, after} = require('node:test');
const {chromium} = require('@playwright/test');

const html = execFileSync('python3', ['-c', 'from project_manager.web import PAGE;print(PAGE)'],
  {encoding:'utf8'}).replace('__TOKEN__', '"fixture"').replace('__HOME__', '"/home"');
let browser;
before(async () => {
  browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
});
after(async () => browser?.close());

async function dashboard(t) {
  const page = await browser.newPage({viewport: {width: 390, height: 844}});
  t.after(() => page.close());
  page.setDefaultTimeout(2500);
  page.on('dialog', dialog => dialog.accept());
  await page.evaluate(() => {
    const parent = {id:'parent',name:'Demo',root:'/demo',services:[{id:'web',checks:[]}],
      links:{},state:'stopped',profiles:['A','B'],profile:'A',external:[]};
    const rows = [parent, ...['one','two'].map(id => ({...parent, id, parent_id:parent.id,
      root:'/demo/'+id, branch:id, profile:null, profiles:id==='one'?['A','B']:[]}))];
    window.requests = [];
    window.fetch = async (path, options) => {
      const data = options.body && JSON.parse(options.body);
      window.requests.push(data || path);
      let result = {};
      if (path==='/api/projects') result = rows;
      if (path.startsWith('/api/worktree-flags')) result = rows.slice(1);
      if (path.startsWith('/api/logs')) {
        if (window.delayLog) await new Promise(resolve=>{window.finishLog=resolve});
        result = {log:'sample'};
      }
      if (data?.action==='profile') rows.find(r=>r.id===data.project).profile=data.profile;
      if (data?.action==='delete') rows.splice(rows.findIndex(r=>r.id===data.project),1);
      return Response.json(result);
    };
  });
  await page.setContent(html);
  await page.locator('.worktree-toggle').click();
  await page.locator('.worktree-remove:enabled').first().waitFor();
  return page;
}

test('selecting a worktree profile targets the child only', async t => {
  const page = await dashboard(t);
  const select = page.locator('.worktree-row select');
  assert.equal(await select.count(),1);
  await select.selectOption('B');
  await page.waitForFunction(()=>document.querySelector('.worktree-row select:enabled')?.value==='B');
  assert.equal(await page.locator('.actions select').inputValue(),'A');
  assert.equal(await page.locator('.worktree-row input:checked').count(),0);
  assert.deepEqual(await page.evaluate(()=>requests.filter(r=>r.action)),[{project:'one',action:'profile',profile:'B'}]);
});

for (const bulk of [false,true]) {
  test('deletion stops open log reads, bulk='+bulk, async t => {
    const page = await dashboard(t);
    await page.getByRole('button',{name:'Журнал one'}).click();
    await page.getByText('sample',{exact:false}).first().waitFor();
    await page.evaluate(()=>{requests.length=0});
    if (bulk) {
      await page.locator('.worktree-bulk input').check();
      await page.locator('.worktree-bulk button').click();
      await page.locator('dialog button.danger').click();
    } else {
      await page.locator('.worktree-remove').first().click();
    }
    await page.waitForFunction(n=>document.querySelectorAll('.worktree-row').length===n,bulk?0:1);
    const requests = await page.evaluate(()=>window.requests);
    assert.equal(requests.filter(r=>r.action==='delete').length,bulk?2:1);
    assert.deepEqual(requests.filter(r=>typeof r==='string' && r.startsWith('/api/logs')),[]);
  });
}

test('delete waits for a log read already in progress', async t => {
  const page = await dashboard(t);
  await page.evaluate(()=>{window.delayLog=true});
  await page.getByRole('button',{name:'Журнал one'}).click();
  await page.waitForFunction(()=>!!window.finishLog);
  await page.locator('.worktree-remove').first().click();
  await page.locator('.worktree-progress').waitFor();
  assert.equal(await page.evaluate(()=>requests.some(r=>r.action==='delete')),false);
  await page.evaluate(()=>window.finishLog());
  await page.waitForFunction(()=>document.querySelectorAll('.worktree-row').length===1);
  assert.equal(await page.evaluate(()=>requests.filter(r=>r.action==='delete').length),1);
});
