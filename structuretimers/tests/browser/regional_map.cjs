/* Exercise the embedded Database map with seed_regional_map.py. */
const {chromium} = require('playwright');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const base = process.env.MAP_BASE_URL || 'http://127.0.0.1:8782';
const output = process.env.MAP_SCREENSHOT_DIR || '/tmp';
const cookies = JSON.parse(fs.readFileSync(process.env.MAP_SESSION_FILE || '/tmp/structure-map-cookies.json'));

async function openMap(browser, user) {
    const page = await browser.newPage({viewport: {width:1600, height:1100}});
    await page.context().addCookies([{
        name:'sessionid', value:cookies[user], domain:new URL(base).hostname, path:'/',
    }]);
    const errors = [];
    page.on('pageerror', e => {
        errors.push(e.message);
        console.error(user, e.message);
    });
    page.on('response', response => {
        const url = new URL(response.url());
        if (url.origin === base && response.status() >= 400) {
            console.error(user, response.status(), url.pathname);
        }
    });
    await page.route('https://images.evetech.net/**', route => route.abort());
    await page.goto(base + '/structuretimers/?tab=preliminary');
    await page.locator('#tbl_manage_recon_filterSelect12').waitFor();
    await page.locator('#st-map-toggle').click();
    const status = async text => {
        try {
            await page.waitForFunction(
                value => document.querySelector('#st-map-status').textContent.includes(value), text
            );
        } catch (error) {
            const actual = await page.locator('#st-map-status').textContent();
            throw new Error(user + ' expected ' + text + ', received ' + actual, {cause:error});
        }
    };
    await status('3 match');
    return {page, errors, status, map: id => page.locator('#st-map-' + id)};
}

async function checkTheme(browser, theme) {
    const {page, errors, status, map} = await openMap(browser, 'creator-' + theme);
    assert.equal(await page.locator('[data-node]').count(), 23);
    assert.equal(await page.locator('g[data-layer=indicators] .st-map-indicator').count(), 26);
    assert.ok(await page.locator('.st-map-name').evaluateAll(nodes =>
        nodes.every(e => e.getBBox().width + 23 <= Number(e.parentElement.querySelector('rect').getAttribute('width')))
    ));
    const system = map('system');
    await system.selectOption('30000001');
    await map('details').getByRole('heading', {name:'Grouped duplicate', exact:true}).waitFor();
    assert.equal(await page.getByText('SECRET-OPSEC', {exact:true}).count(), 0);
    await map('spacing').selectOption('2.2');
    await map('labels').check();
    await page.screenshot({path:output + '/regional-map-' + theme + '.png', fullPage:true});
    await map('labels').uncheck();

    // The map follows the filtered table. Combine a standing filter and a text search.
    await page.locator('#tbl_manage_recon_filterSelect12').click();
    await page.locator('#tbl_manage_recon_filterSelect12_menu input[value=hostile]').check();
    await page.evaluate(() => $('#tbl_manage_recon').DataTable().search('Upcoming active').draw());
    await page.waitForFunction(() => document.querySelectorAll('#st-map-details .st-map-timer').length === 1);
    await map('details').getByRole('heading', {name:'Upcoming active', exact:true}).waitFor();
    await map('range').selectOption('super');
    await map('source-search').fill('External');
    await map('source').locator('option[value="32000000"]').waitFor({state:'attached'});
    await map('source').selectOption('32000000');
    await status('Range ≤ 6 LY');

    const svg = page.locator('.st-system-map');
    const before = await svg.getAttribute('viewBox');
    await map('zoom-in').click();
    assert.notEqual(await svg.getAttribute('viewBox'), before);
    await map('refresh').click();
    await status('Range ≤ 6 LY');
    assert.notEqual(await svg.getAttribute('viewBox'), before);
    await map('clear').click();
    await page.locator('[data-node="30000002"]').focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelector('#st-map-system').value === '30000002');
    await map('fit').click();
    const canvas = await map('canvas').boundingBox();
    await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
    await page.mouse.down();
    await page.mouse.move(canvas.x + canvas.width / 2 + 70, canvas.y + canvas.height / 2 + 50, {steps:8});
    await page.mouse.up();
    assert.equal(await system.inputValue(), '30000002');
    await system.selectOption('30000024');
    await page.getByText('Schematic position unavailable in the SDE.', {exact:false}).waitFor();

    await page.setViewportSize({width:390, height:844});
    if (await page.locator('#sidebar.show').count()) {
        await page.locator('[data-bs-target="#sidebar"]').click();
        await page.locator('#sidebar.show').waitFor({state:'hidden'});
    }
    await map('fit').click();
    await page.screenshot({path:output + '/regional-map-' + theme + '-mobile.png', fullPage:true});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
    await map('region').selectOption('10000002');
    await page.waitForFunction(() => document.querySelectorAll('[data-node]').length === 500);
    assert.equal(await map('region').locator('option[value="10000003"]').count(), 0);
    await page.route('**/geography/**', route => route.fulfill({json:{nodes:[], edges:[]}}));
    await map('region').selectOption('10000001');
    await status('This region has no systems in the installed SDE.');
    assert.equal(await page.locator('[data-node]').count(), 0);
    assert.deepEqual(errors, []);
    console.log(theme + ' passed grouping, table filters, external range, keyboard controls, zoom, mobile and sparse maps.');
    await page.context().close();
}

async function checkReader(browser) {
    const {page, errors, status, map} = await openMap(browser, 'reader-darkly');
    const unexpected = [];
    page.on('request', request => {
        if (/\/map\/data\/(details|structures)\//.test(request.url())) unexpected.push(request.url());
    });
    await map('system').selectOption('30000001');
    await map('system').selectOption('30000002');
    assert.equal(await map('detail-title').textContent(), 'SYSTEM-01');
    assert.equal(await map('details').getByRole('link', {name:'Edit', exact:true}).count(), 0);
    assert.equal(await map('details').getByRole('button', {name:'Still there', exact:true}).count(), 0);
    await map('structures').uncheck();
    await map('refresh').click();
    await status('Structure layer off');
    assert.equal(await page.locator('.st-map-indicator').count(), 0);
    await map('structures').check();
    await status('3 match');
    assert.deepEqual(unexpected, []);

    // Range requests are asynchronous. A stale response must not replace a new selection.
    await map('range').selectOption('super');
    await map('source-search').fill('External');
    await map('source').locator('option[value="32000000"]').waitFor({state:'attached'});
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    await page.route('**/range/**', async route => {
        await pending;
        await route.continue().catch(() => {});
    });
    const requested = page.waitForRequest('**/range/**');
    await map('source').selectOption('32000000');
    await requested;
    await map('range').selectOption('none');
    release();
    await status('3 match');
    assert.ok(!(await map('status').textContent()).includes('Range ≤'));
    await page.unroute('**/range/**');
    await page.route('**/range/**', route => route.fulfill({status:503, json:{error:'Synthetic layer failure'}}));
    await map('range').selectOption('super');
    await status('Synthetic layer failure Use Refresh to retry.');
    await page.unroute('**/range/**');
    await map('refresh').click();
    await status('Range ≤ 6 LY');
    assert.deepEqual(errors, []);
    console.log('Passed reader permissions, local row selection, layer toggles, cancellation and retry.');
    await page.context().close();
}

(async () => {
    const browser = await chromium.launch({args:['--no-proxy-server']});
    for (const theme of ['flatly', 'darkly', 'materia']) await checkTheme(browser, theme);
    await checkReader(browser);
    await browser.close();
})().catch(error => { console.error(error); process.exit(1); });
