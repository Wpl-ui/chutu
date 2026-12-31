#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawnSync } = require('node:child_process');
const { join } = path;

const root = path.resolve(__dirname, '..');
const wheel = 'https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl';
const digest = 'bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3';
const hash = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const args = process.argv.slice(2);

function run(executable, argv, env, capture = false, cwd = root) {
  const proc = spawnSync(executable, argv, {
    shell: false, windowsHide: true, cwd, env, encoding: 'utf8',
    stdio: capture ? ['ignore', 'pipe', 'inherit'] : 'inherit',
  });
  if (proc.error) throw proc.error;
  if (proc.status !== 0) throw Error(path.basename(executable) + ' failed (' + proc.status + ').');
  return proc.stdout;
}

function provision(home, venv, python, env) {
  const tmp = fs.mkdtempSync(join(home, 'setup-'));
  try {
    const system = join(process.env.SystemRoot, 'System32');
    const zip = join(tmp, 'uv.whl');
    console.log('Preparing a private Python environment for Chutu...');
    run(join(system,'curl.exe'), ['-q','--proto','=https','--fail','--silent','--show-error',
      '--max-time','240','--retry','2','--output',zip,wheel],env);
    if (hash(zip) !== digest) throw Error('Installer verification failed. No downloaded program was run.');
    const tar = join(system, 'tar.exe');
    const member = run(tar,['-tf','uv.whl'],env,true,tmp).split(/\r?\n/).find(
      name => /^uv-0\.14\.0\.data\/scripts\/uv\.exe$/.test(name));
    if (!member) throw Error('Unexpected uv archive structure.');
    run(tar,['-xf','uv.whl',member],env,false,tmp);
    const uv = join(tmp,member);
    const isolated = { ...env, UV_PYTHON_INSTALL_DIR: join(home,'python'),
      UV_PYTHON_INSTALL_REGISTRY: '0', UV_CACHE_DIR: join(tmp,'cache'),
      UV_NO_PROGRESS: '1', UV_LINK_MODE: 'copy', TEMP: tmp, TMP: tmp };
    run(uv,['--no-config','venv','--no-project','--managed-python','--python','cpython@3.13',venv],isolated);
    run(uv,['--no-config','pip','sync','--python',python,'--require-hashes','--no-build',
      '--default-index','https://pypi.org/simple',join(root,'requirements.lock')],isolated);
    run(python,['-I','-B','-c','from mcp.server.fastmcp import FastMCP; import win32com.client, pythoncom, tomlkit'],env);
    fs.writeFileSync(join(venv,'ready'),hash(join(root,'requirements.lock')), {flag:'wx'});
  } finally {
    fs.rmSync(tmp,{recursive:true,force:true,maxRetries:5});
  }
}

function alive(pid) {
  try { process.kill(pid,0); return true; }
  catch (e) { return e.code !== 'ESRCH'; }
}

function acquire(lock) {
  try { return fs.openSync(lock,'wx'); }
  catch (e) { if (e.code !== 'EEXIST') throw e; }
  const pid = Number(fs.readFileSync(lock,'utf8'));
  if (!Number.isInteger(pid) || pid <= 0 || alive(pid))
    throw Error('Another Chutu setup may be running. If not, delete ' + lock + ' and try again.');
  fs.unlinkSync(lock);
  return fs.openSync(lock,'wx');
}

function main() {
  if (args.includes('--help') || args.includes('-h')) {
    console.log('Chutu for GstarCAD on Windows x64\n' +
      'Default: install for detected clients. Options: --agents codex,claude-code,cursor | --all\n' +
      'Use --check to verify or --uninstall to disconnect. Neither edits drawings or learned rules.');
    return;
  }
  if (process.platform !== 'win32' || process.arch !== 'x64' || +process.versions.node.split('.')[0] < 20)
    throw Error('Use Node.js 20+ x64 on Windows. The standalone skill works on other platforms.');
  const home = join(process.env.LOCALAPPDATA || join(os.homedir(),'AppData','Local'),'Chutu');
  if (!path.isAbsolute(home)) throw Error('Expected an absolute local app data directory.');
  const key = hash(join(root,'requirements.lock'));
  const venv = join(home,'runtimes',key.slice(0,16));
  const python = join(venv,'Scripts','python.exe');
  const env = Object.fromEntries(Object.entries(process.env).filter(
    ([key])=> !/^(UV_|PIP_|PYTHON|VIRTUAL_ENV|CONDA_)/i.test(key)));
  const ready = join(venv,'ready');
  const installed = fs.existsSync(python) && fs.existsSync(ready) && fs.readFileSync(ready,'utf8') === key;
  if (!installed && (args.includes('--check') || args.includes('--uninstall')))
    throw Error('No matching runtime. Use the installer version used for this installation.');
  fs.mkdirSync(home,{recursive:true});
  const lock = join(home,'install.lock');
  const fd = acquire(lock);
  try {
    fs.writeSync(fd,String(process.pid));
    if (!installed) {
      // Without a matching ready marker this is only an interrupted setup, and the lock is held.
      fs.rmSync(venv,{recursive:true,force:true,maxRetries:5});
      fs.mkdirSync(path.dirname(venv),{recursive:true});
      try { provision(home,venv,python,env); }
      catch (e) {
        fs.rmSync(venv,{recursive:true,force:true,maxRetries:5});
        throw e;
      }
    }
    const setup = spawnSync(python,['-I','-B','-u',join(root,'installer.py'),...args],
      {shell:false,windowsHide:true,cwd:root,env,stdio:'inherit'});
    if (setup.error) throw setup.error;
    // The installer already explained any failure. Keep its exit code, including 3 for CAD offline.
    process.exitCode = setup.status ?? 1;
  } finally {
    fs.closeSync(fd);
    fs.unlinkSync(lock);
  }
}
try { main(); } catch (e) {
  console.error('Chutu: ' + e.message);
  process.exitCode = 1;
}
