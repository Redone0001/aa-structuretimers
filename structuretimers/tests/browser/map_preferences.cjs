/* Run on a fresh instance of seed_regional_map.py. This test reserves campaign systems. */
const {chromium} = require('playwright');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const base = process.env.MAP_BASE_URL || 'http://127.0.0.1:8783';
const output = process.env.MAP_SCREENSHOT_DIR || '/tmp';
const cookies = JSON.parse(fs.readFileSync(process.env.MAP_SESSION_FILE || '/tmp/structure-map-cookies.json'));

(async () => {
    const browser = await chromium.launch({args: ['--no-proxy-server']});
    const page = await browser.newPage({viewport: {width:1600, height:1100}});
    await page.context().addCookies([{
        name: 'sessionid', value: cookies['creator-' + (process.env.MAP_THEME || 'darkly')],
        domain: new URL(base).hostname, path: '/',
    }]);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const map = id => page.locator('#st-map-' + id);
    const status = text => page.waitForFunction(
        value => document.querySelector('#st-map-status').textContent.includes(value), text
    );
    await page.goto(base + '/structuretimers/?tab=preliminary');
    await page.locator('#tbl_manage_recon_filterSelect12').waitFor();
    await map('toggle').click();
    await status('3 match');
    assert.equal(await map('region').locator('option').count(), 2);
    await map('test-regions').check();
    await page.waitForFunction(() => document.querySelector('#st-map-region').options.length === 5);
    await map('region').selectOption('10008000');
    await status('1 systems');
    await map('spacing').selectOption('1.6');
    await map('gates').uncheck();
    await map('labels').check();
    await map('zoom-in').click();
    const viewport = await page.locator('.st-system-map').getAttribute('viewBox');
    // Saving is debounced. Geography can finish before the saved zoom is applied.
    await page.waitForFunction(expected => {
        const saved = window.StructureMapPreferences.load('st_regional_map');
        const box = saved.viewport;
        return saved.region === '10008000' && box &&
            [box.x, box.y, box.width, box.height].join(' ') === expected;
    }, viewport);
    await page.reload();
    await status('1 systems');
    await page.waitForFunction(expected =>
        document.querySelector('.st-system-map')?.getAttribute('viewBox') === expected, viewport);
    assert.ok(await map('collapse').isVisible());
    assert.equal(await map('region').inputValue(), '10008000');
    assert.equal(await map('spacing').inputValue(), '1.6');
    assert.equal(await map('gates').isChecked(), false);
    assert.ok(await map('labels').isChecked());
    assert.equal(await page.locator('.st-system-map').getAttribute('viewBox'), viewport);
    await map('test-regions').uncheck();
    await page.waitForFunction(() => document.querySelector('#st-map-region').options.length === 2);
    assert.notEqual(await map('region').inputValue(), '10008000');

    await page.goto(base + '/structuretimers/campaigns/' + (process.env.MAP_CAMPAIGN_ID || '1') + '/');
    await page.getByRole('button', {name:'Map view', exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#campaign-map-status').textContent.includes('3 campaign systems'));
    assert.equal(await page.locator('[data-node]').count(), 2);
    assert.equal(await page.locator('.st-map-indicator').count(), 26);
    await page.locator('[data-node="30000001"]').focus();
    await page.keyboard.press('Enter');
    await page.locator('[data-node="30000002"]').focus();
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#campaign-selected-count').textContent(), '2');
    await page.getByRole('button', {name:'Reserve selected', exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#campaign-action-status').textContent === 'Saved');
    await page.waitForFunction(() => document.querySelector('.st-map-name').textContent.includes('◐'));
    assert.equal(await page.locator('#campaign-selected-count').textContent(), '2');
    await page.getByRole('link', {name:'Add recon', exact:true}).waitFor();
    await page.locator('#campaign-map-spacing').selectOption('1.6');
    await page.locator('#campaign-map-zoom-in').click();
    const box = await page.locator('.st-system-map').getAttribute('viewBox');
    await page.getByRole('button', {name:'Mark selected complete', exact:true}).click();
    await page.waitForFunction(() => document.querySelector('.st-map-name').textContent.includes('✓'));
    assert.equal(await page.locator('.st-system-map').getAttribute('viewBox'), box);
    await page.locator('#campaign-map-system').selectOption('30000024');
    await page.getByText('Schematic position unavailable in the SDE.', {exact:false}).waitFor();
    await page.screenshot({path:output + '/campaign-sde-desktop.png', fullPage:true});
    await page.setViewportSize({width:390, height:844});
    if (await page.locator('#sidebar.show').count()) {
        await page.locator('[data-bs-target="#sidebar"]').click();
        await page.locator('#sidebar.show').waitFor({state:'hidden'});
    }
    await page.locator('#campaign-map-fit').click();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    await page.screenshot({path:output + '/campaign-sde-mobile.png', fullPage:true});
    assert.deepEqual(errors, []);
    console.log('Passed saved map preferences, hidden test regions, campaign selection, reservations, completion and mobile layout.');
    await browser.close();
})().catch(error => { console.error(error); process.exit(1); });
