// Exercise the patched keyboard and refresh logic without loading GNOME Shell.
// Run with node test-osk.cjs /path/to/unpacked/extension.js.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {setImmediate: tick} = require('node:timers/promises');
const script = require('node:fs').readFileSync(process.argv[2], 'utf8');

// Run the vendor methods in the scope of these minimal GNOME mocks.
function section(from, to) {
    const i = script.indexOf(from), j = script.indexOf(to, i + 1);
    assert(i >= 0 && j > i, from);
    return script.slice(i, j);
}
const major = 46, GObject = {registerClass() {}, signal_handler_is_connected: () => true};
const Main = {keyboard: {}, layoutManager: {monitors: [{}], primaryMonitor: {}}};
const Clutter = {get_current_event_time: () => 1, KeyState: {PRESSED: '+', RELEASED: '-'}};

function makeKeyboard(events) {
    class Dialog { destroy() { events.push('destroy'); } }
    const start = script.indexOf('class Keyboard extends Dialog');
    assert(start >= 0);
    const Keyboard = eval(script.slice(start) + '\nKeyboard');
    return Object.assign(new Keyboard(), {
        inputDevice: {notify_key: (_, code, state) => events.push(state + code)},
        keymap: {disconnect: n => events.push('disconnect' + n)}, capsLockConnect: 1, numLockConnect: 2,
        nonDragBlocker: null, oldBottomDragAction: null, mod: [], modBtns: []
    });
}

test('immediate disable releases keys, disconnects handlers, and ignores late callbacks', () => {
    const events = [], k = makeKeyboard(events);
    k.sendKey([29, 30]);
    const callback = k.keyTimeoutFunc;
    k.destroy();
    assert.equal(k.inputDevice, null);
    assert.equal(k.keyTimeout, null);
    callback();
    k.sendKey([31]);
    assert.deepEqual(events, ['+29', '+30', '-30', '-29', 'disconnect1', 'disconnect2', 'destroy']);
});

test('null device before scheduled release does not prevent disconnects', () => {
    const events = [], k = makeKeyboard(events);
    k.sendKey([31]);
    k.inputDevice = null;
    k.destroy();
    assert.deepEqual(events, ['+31', 'disconnect1', 'disconnect2', 'destroy']);
});

test('disable with held Ctrl releases it', () => {
    const events = [], k = makeKeyboard(events);
    k.setNormMod({char: {code: 29}, add_style_class_name() {}});
    k.destroy();
    assert.deepEqual(events, ['+29', '-29', 'disconnect1', 'disconnect2', 'destroy']);
});

function refreshFixture() {
    let keycodes, layouts, currentMonitorId, extract_dir = '', failBuild = false;
    const requests = [], errors = [], stock = {}, KeyboardUI = {KeyboardManager: class {}};
    const KeyboardManager = {getKeyboardManager: () => ({})};
    const GLib = {}, Gio = {FileQueryInfoFlags: {}, File: {new_for_path() {
        return {query_info_async(a, b, c, d, callback) { callback(this); }, query_info_finish() {}};
    }}};
    Object.assign(Main.keyboard, {_a11yApplicationsSettings: stock, _syncEnabled() {}});
    const keycodesFile = () => 'keys', normalizeCustomLayouts = () => [];
    // Hold each read open until the test supplies its data, including out-of-order completions.
    const loadFile = () => new Promise(resolve => requests.push(value => resolve(Buffer.from(JSON.stringify(value)))));
    class Keyboard {
        constructor() { if (failBuild) throw Error('build failed'); }
        destroy() { this.destroyed = true; }
    }
    const Ext = eval('class Extension { start() {' + section('this._refreshToken = (this._refreshToken', 'refresh()\n') +
        '}\n' + section('    _hideStockKeyboard() {', '    _nextInputSource() {') + '}\nExtension');
    const ext = Object.assign(new Ext(), {settings: {get_string: () => ''}, fail: err => errors.push(err.message)});
    ext.start();
    async function refresh(...responses) {
        ext.refresh();
        await tick();
        for (const value of responses) {
            requests.shift()(value);
            await tick();
        }
    }
    return {ext, errors, stock, requests, refresh, fail: () => { failBuild = true; }, data: () => [keycodes, layouts]};
}

test('failed rebuild after destroying the old OSK restores the stock keyboard', async () => {
    const {ext, stock, refresh, errors, fail} = refreshFixture();
    await refresh('keys', 'layouts');
    const first = ext.Keyboard;
    assert.notEqual(Main.keyboard._a11yApplicationsSettings, stock);
    fail();
    await refresh('new keys');
    assert.equal(first.destroyed, true);
    assert.equal(ext.Keyboard, null);
    assert.equal(Main.keyboard._a11yApplicationsSettings, stock);
    assert.deepEqual(errors, ['build failed']);
});

for (const file of ['keycodes', 'layouts']) {
    test(`stale ${file} never overwrite a newer load`, async () => {
        const {ext, requests, refresh, errors, data} = refreshFixture();
        if (file === 'layouts')
            await refresh('old keys');
        else
            await refresh();
        const stale = requests.shift();
        await refresh('new keys', 'new layouts');
        const current = ext.Keyboard;
        stale('old');
        await tick();
        assert.deepEqual(data(), ['new keys', 'new layouts']);
        assert.equal(ext.Keyboard, current);
        assert.deepEqual(errors, []);
    });
}
