import { spawn } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [chrome, app, evidence, cases, checkModule] = process.argv.slice(2);
const child = spawn(chrome, [
  '--headless=new', '--remote-debugging-pipe',
  '--disable-background-networking', '--disable-component-update', '--no-first-run',
  '--no-default-browser-check', '--disable-breakpad', '--disable-crash-reporter', '--user-data-dir=' + path.join(evidence, 'profile'),
], { stdio: ['ignore', 'ignore', 'inherit', 'pipe', 'pipe'] });

let id = 0;
const pending = new Map();
let buffer = '';
let sessionId;
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const message = { id: ++id, method, params, sessionId };
    pending.set(id, { resolve, reject });
    child.stdio[3].write(JSON.stringify(message) + '\0');
  });
}
child.stdio[4].setEncoding('utf8');
child.stdio[4].on('data', chunk => {
  buffer += chunk;
  while (buffer.includes('\0')) {
    const end = buffer.indexOf('\0');
    const event = JSON.parse(buffer.slice(0, end));
    buffer = buffer.slice(end + 1);
    const call = pending.get(event.id);
    if (!call) continue;
    pending.delete(event.id);
    if (event.error) call.reject(new Error(event.error.message));
    else call.resolve(event.result);
  }
});
function rejectPending(error) {
  for (const call of pending.values()) call.reject(error);
  pending.clear();
}
child.on('error', rejectPending);
const browserExited = new Promise(resolve => child.once('exit', (code, signal) => {
  rejectPending(new Error('Browser exited: ' + (signal || code)));
  resolve();
}));

async function evaluate(fn, value) {
  const response = await send('Runtime.evaluate', {
    expression: '(' + fn.toString() + ')(' + JSON.stringify(value) + ')',
    returnByValue: true,
    awaitPromise: true,
  });
  if (response.exceptionDetails) throw new Error(response.exceptionDetails.text);
  return response.result.value;
}
async function navigate() {
  const url = pathToFileURL(app).href;
  const page = await send('Page.navigate', {url});
  if (page.errorText) throw new Error(page.errorText);
  for (let attempt = 0; attempt < 40; attempt++) {
    if (await evaluate(href => location.href === href && document.readyState === 'complete', url)) return;
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  throw new Error('Browser fixture did not load');
}
async function capture(name) {
  const picture = await send('Page.captureScreenshot', {format: 'png'});
  await writeFile(path.join(evidence, name + '.png'), Buffer.from(picture.data, 'base64'));
}
async function click(text) {
  return evaluate(label => {
    const button = [...document.querySelectorAll('button')].find(el => el.textContent.trim().toLowerCase() === label);
    if (!button || button.disabled) return false;
    button.click();
    return true;
  }, text);
}
const state = () => evaluate(() => ({
  items: [...document.querySelectorAll('li')].map(li => ({
    label: li.textContent.trim(), checked: li.querySelector('input[type=checkbox]')?.checked,
  })),
  usable: Boolean(document.querySelector('form input')),
  fits: document.documentElement.scrollWidth <= innerWidth,
}));
async function add(text) {
  await evaluate(label => {
    const input = document.querySelector('form input');
    input.value = label;
    input.dispatchEvent(new Event('input', {bubbles: true}));
  }, text);
  return click('add');
}

try {
  await mkdir(evidence, {recursive: true});
  const { targetId } = await send('Target.createTarget', {url: 'about:blank'});
  ({ sessionId } = await send('Target.attachToTarget', {targetId, flatten: true}));
  await send('Page.enable');
  await send('Network.enable');
  await send('Network.setBlockedURLs', {urls: ['http://*', 'https://*', 'ws://*', 'wss://*']});
  async function setViewport(width, height) {
    await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
  }
  if (checkModule) {
    const { measure } = await import(pathToFileURL(checkModule).href);
    console.log(JSON.stringify(await measure({navigate, evaluate, state, add, setViewport, capture}, JSON.parse(cases))));
  } else {
    const rows = [];
    for (const [width, height] of JSON.parse(cases)) {
      await setViewport(width, height);
      await navigate();
      await evaluate(() => localStorage.clear());
      await navigate();
      const empty = await state();
      const long = 'Long label ' + 'x'.repeat(189);
      const added = await add('Retain this item') && await add(long);
      await navigate();
      const populated = await state();
      const labelsPersist = added && populated.items.map(item => item.label).join('\n') === 'Retain this item\n' + long;
      const toggled = await evaluate(() => {
        const inputs = document.querySelectorAll('li input[type=checkbox]');
        if (inputs.length !== 2) return false;
        inputs[1].click();
        return true;
      });
      await navigate();
      const checked = await state();
      const checksPersist = toggled && checked.items[1]?.checked === true && checked.items[0]?.checked === false;
      await capture('populated-' + width + 'x' + height);
      // Set the precondition independently so clearing is still tested when persistence failed.
      if (!checksPersist) await evaluate(() => {
        const checkbox = document.querySelectorAll('li input[type=checkbox]')[1];
        if (checkbox && !checkbox.checked) checkbox.click();
      });
      const cleared = await click('clear completed');
      await navigate();
      const remaining = await state();
      await capture('cleared-' + width + 'x' + height);
      rows.push({ width, height, labels_persist: labelsPersist, checks_persist: checksPersist,
        clear_completed: cleared && remaining.items.length === 1 && remaining.items[0].label === 'Retain this item'
          && remaining.items[0].checked === false,
        responsive: empty.fits && populated.fits && remaining.fits,
        empty_and_populated: empty.items.length === 0 && empty.usable && populated.items.length === 2 && populated.usable,
      });
    }
    console.log(JSON.stringify(rows));
  }
} finally {
  if (child.exitCode === null && child.signalCode === null) {
    sessionId = undefined;
    try {
      await send('Browser.close');
    } catch (error) {
      if (child.exitCode === null && child.signalCode === null) throw error;
    }
    await browserExited;
  }
}
