const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { mkdtempSync, mkdirSync, readFileSync, writeFileSync, existsSync, renameSync, realpathSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

const root = path.resolve(__dirname, '..');
const cli = path.join(root, 'bin/remind-me-again.cjs');

function run(args, options = {}) {
  return spawnSync(process.execPath, [cli, ...args], {
    encoding: 'utf8',
    ...options,
  });
}

test('help and invalid arguments do not invoke Python', () => {
  const env = { ...process.env, PATH: '' };
  assert.equal(run(['--help'], { env }).status, 0);
  for (const args of [
    [], ['unknown'], ['install', '--update'], ['install', '--skills-dir'],
    ['install', '--cwd', '/tmp/project'], ['update', '--cwd', '/tmp/project'],
    ['setup-mcp', '--cwd'], ['setup-mcp', '--approve', '--approve'],
    ['setup-mcp', '--unknown'],
    ['migrate-launcher', '--approve'], ['migrate-launcher', '--global', '--global'],
    ['migrate-launcher', '--cwd'],
    ['launch', '--skills-dir'],
    ['settings', '--approve'], ['settings', '--skills-dir', '/tmp/skills'],
    ['settings', '--cwd'], ['settings', '--cwd', 'one', '--cwd', 'two'],
  ]) {
    const result = run(args, { env });
    assert.equal(result.status, 2);
    assert.match(result.stderr, /Usage:/);
  }
});

test('launcher migration previews safely and only runs with a launcher installed', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-migrate-'));
  try {
    const skills = path.join(temporary, 'skills');
    const repo = path.join(temporary, 'project');
    const env = { ...process.env, HOME: temporary, COPILOT_HOME: path.join(temporary, '.copilot') };
    assert.equal(run(['migrate-launcher', '--skills-dir', skills], { env }).status, 1);
    assert.equal(run(['install', '--skills-dir', skills], { env }).status, 0);
    assert.equal(spawnSync('git', ['init', '-q', repo]).status, 0);
    const options = ['--skills-dir', skills, '--cwd', repo];
    const setup = run(['setup-mcp', ...options, '--approve'], { env });
    assert.equal(setup.status, 0, setup.stderr);
    const globalSetup = spawnSync('python3', [
      '-B', path.join(skills, 'remind-me-again/scripts/autosave.py'),
      'configure', '--scope', 'global', '--mode', 'on', '--cwd', repo,
    ], { env, encoding: 'utf8' });
    assert.equal(globalSetup.status, 0, globalSetup.stderr);
    const globalHook = path.join(temporary, '.copilot/hooks/session-info.json');
    const globalSettings = path.join(temporary, '.copilot/session-info-settings.json');
    const globalBefore = readFileSync(globalSettings, 'utf8');
    const mcp = path.join(repo, '.mcp.json');
    const hook = path.join(repo, '.github/hooks/session-info.json');
    const settings = path.join(repo, '.github/session-info.json');
    const permissions = path.join(temporary, '.copilot/permissions-config.json');
    const before = [mcp, hook, settings, permissions].map((file) => readFileSync(file, 'utf8'));
    const preview = run(['migrate-launcher', ...options, '--dry-run'], { env });
    assert.equal(preview.status, 0, preview.stderr);
    assert.match(preview.stdout, /Would remove\/update/);
    assert.deepEqual([mcp, hook, settings, permissions].map((file) => readFileSync(file, 'utf8')), before);

    const launcher = path.join(skills, 'remind-me-again/scripts/launcher.py');
    renameSync(launcher, `${launcher}.temporarily-missing`);
    const blocked = run(['migrate-launcher', ...options], { env });
    assert.equal(blocked.status, 1);
    assert.match(blocked.stderr, /launcher.*not.*installed/i);
    assert.deepEqual([mcp, hook, settings, permissions].map((file) => readFileSync(file, 'utf8')), before);
    renameSync(`${launcher}.temporarily-missing`, launcher);

    const migrated = run(['migrate-launcher', ...options], { env });
    assert.equal(migrated.status, 0, migrated.stderr);
    assert.equal(existsSync(mcp), false);
    assert.equal(existsSync(hook), false);
    assert.equal(readFileSync(settings, 'utf8'), before[2]);
    assert.equal(readFileSync(permissions, 'utf8'), before[3]);
    assert.equal(existsSync(globalHook), true);
    const repeated = run(['migrate-launcher', ...options], { env });
    assert.equal(repeated.status, 0, repeated.stderr);
    const globalPreview = run(['migrate-launcher', ...options, '--global', '--dry-run'], { env });
    assert.equal(globalPreview.status, 0, globalPreview.stderr);
    assert.match(globalPreview.stdout, /affects all projects/);
    assert.equal(existsSync(globalHook), true);
    const globalMigration = run(['migrate-launcher', ...options, '--global'], { env });
    assert.equal(globalMigration.status, 0, globalMigration.stderr);
    assert.equal(existsSync(globalHook), false);
    assert.equal(readFileSync(globalSettings, 'utf8'), globalBefore);
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('launch uses the installed launcher and forwards Copilot options', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-launch-'));
  try {
    const skills = path.join(temporary, 'skills');
    const repo = path.join(temporary, 'project');
    const nested = path.join(repo, 'nested');
    const bin = path.join(temporary, 'bin');
    const marker = path.join(temporary, 'launched.json');
    const env = {
      ...process.env, HOME: temporary, COPILOT_HOME: path.join(temporary, '.copilot'),
      PATH: `${bin}${path.delimiter}${process.env.PATH}`, RMA_TEST_MARKER: marker,
    };
    assert.equal(spawnSync('git', ['init', '-q', repo]).status, 0);
    mkdirSync(nested);
    mkdirSync(bin);
    writeFileSync(path.join(bin, 'copilot'), `#!/usr/bin/env python3
import json, os, pathlib, sys
plugin = pathlib.Path(sys.argv[sys.argv.index("--plugin-dir") + 1])
with open(os.environ["RMA_TEST_MARKER"], "w") as out:
    json.dump({"args": sys.argv[1:], "cwd": os.getcwd(),
               "bound": os.environ.get("REMIND_ME_AGAIN_LAUNCH_PROJECT"),
               "manifest": json.loads((plugin / ".claude-plugin/plugin.json").read_text())}, out)
`, { mode: 0o755 });
    assert.equal(run(['install', '--skills-dir', skills], { env }).status, 0);
    const result = run([
      'launch', '--skills-dir', skills, '--', '--model', 'example', '--resume=abc',
    ], { env, cwd: nested });
    assert.equal(result.status, 0, result.stderr);
    const launched = JSON.parse(readFileSync(marker, 'utf8'));
    assert.deepEqual(launched.args.slice(0, 3), ['--model', 'example', '--resume=abc']);
    assert.equal(launched.args[launched.args.length - 2], '--plugin-dir');
    assert.equal(launched.cwd, realpathSync(nested));
    assert.equal(launched.bound, realpathSync(repo));
    assert.equal(launched.manifest.name, 'remind-me-again');
    assert.equal(existsSync(launched.args[launched.args.indexOf('--plugin-dir') + 1]), false);
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('settings uses bundled helper without installation and leaves configuration unchanged', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-settings-'));
  try {
    const repo = path.join(temporary, 'project with spaces');
    assert.equal(spawnSync('git', ['init', '-q', repo]).status, 0);
    const mcp = path.join(repo, '.mcp.json');
    const original = JSON.stringify({ mcpServers: {
      'remind-me-again': {
        tools: ['get_checkpoint_context', 'save_checkpoint'],
        env: { TOKEN: 'do-not-display' },
      },
    } });
    writeFileSync(mcp, original);
    const env = { ...process.env, HOME: temporary, COPILOT_HOME: path.join(temporary, '.copilot') };
    const result = run(['settings', '--cwd', repo], { env });
    assert.equal(result.status, 0, result.stderr);
    for (const value of ['autosave', 'autoread', 'Checkpoint transport: shell',
      'get_checkpoint_context', 'save_checkpoint', mcp]) {
      assert.ok(result.stdout.includes(value), result.stdout);
    }
    assert.ok(!result.stdout.includes('do-not-display'));
    assert.equal(readFileSync(mcp, 'utf8'), original);
    assert.equal(existsSync(path.join(temporary, '.copilot')), false);
    assert.equal(existsSync(path.join(repo, '.github')), false);
    const outside = run(['settings'], { env, cwd: temporary });
    assert.equal(outside.status, 0, outside.stderr);
    assert.match(outside.stdout, /outside a Git repository/);
    writeFileSync(mcp, 'not json');
    const invalid = run(['settings', '--cwd', repo], { env });
    assert.equal(invalid.status, 1);
    assert.match(invalid.stderr, /Session-info autosave error/);
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('missing Python produces an actionable error', () => {
  const result = run(['install'], { env: { ...process.env, PATH: '' } });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /Python 3.9/);
});

test('install, explicit update, and uninstall share the Python installer', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-npm-'));
  try {
    const skills = path.join(temporary, 'skills with spaces');
    const args = ['--skills-dir', skills];
    assert.equal(run(['install', ...args]).status, 0);
    const destination = path.join(skills, 'remind-me-again');
    assert.ok(existsSync(path.join(destination, 'scripts/autosave.py')));
    const duplicate = run(['install', ...args]);
    assert.equal(duplicate.status, 1);
    assert.match(duplicate.stderr, /already exists/);
    assert.equal(run(['update', ...args]).status, 0);
    assert.equal(run(['uninstall', ...args, '--cwd', temporary]).status, 0);
    assert.equal(existsSync(destination), false);
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('npm tarball contains every helper and can install outside the checkout', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-pack-'));
  try {
    const packed = spawnSync('npm', [
      'pack', '--json', '--ignore-scripts', '--pack-destination', temporary,
    ], { cwd: root, encoding: 'utf8' });
    assert.equal(packed.status, 0, packed.stderr);
    const [manifest] = JSON.parse(packed.stdout);
    const files = manifest.files.map((file) => file.path);
    for (const filename of [
      'install.py', 'bin/remind-me-again.cjs', 'remind-me-again/SKILL.md',
      'remind-me-again/scripts/storage.py', 'remind-me-again/scripts/save_summary.py',
      'remind-me-again/scripts/rollup.py', 'remind-me-again/scripts/retrieval.py',
      'remind-me-again/scripts/autosave.py', 'LICENSE', 'README.md',
      'remind-me-again/scripts/checkpoint_mcp.py', 'remind-me-again/scripts/setup_mcp.py',
      'remind-me-again/scripts/migrate_storage.py', 'remind-me-again/scripts/copilot-wrapper.sh',
      'docs/installation.md', 'docs/usage.md', 'docs/automation.md',
      'docs/mcp-setup.md', 'docs/maintainers.md', 'RELEASE_FLOW.md',
    ]) {
      assert.ok(files.includes(filename), `Missing ${filename}`);
    }
    assert.ok(files.every((file) => !/tests\/|\.DS_Store|__pycache__|^dist\//.test(file)));
    const extracted = spawnSync('tar', [
      '-xzf', path.join(temporary, manifest.filename), '-C', temporary,
    ], { encoding: 'utf8' });
    assert.equal(extracted.status, 0, extracted.stderr);
    const skills = path.join(temporary, 'installed');
    const installed = spawnSync(process.execPath, [
      path.join(temporary, 'package/bin/remind-me-again.cjs'),
      'install', '--skills-dir', skills,
    ], { cwd: temporary, encoding: 'utf8' });
    assert.equal(installed.status, 0, installed.stderr);
    assert.equal(
      readFileSync(path.join(skills, 'remind-me-again/SKILL.md'), 'utf8'),
      readFileSync(path.join(root, 'remind-me-again/SKILL.md'), 'utf8'),
    );
    assert.equal(
      readFileSync(path.join(skills, 'remind-me-again/scripts/copilot-wrapper.sh'), 'utf8'),
      readFileSync(path.join(root, 'remind-me-again/scripts/copilot-wrapper.sh'), 'utf8'),
    );
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('setup-mcp uses the installed helper and supports a no-write preview', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-setup-'));
  try {
    const skills = path.join(temporary, 'skills');
    assert.equal(run(['setup-mcp', '--skills-dir', skills]).status, 1);
    assert.equal(run(['install', '--skills-dir', skills]).status, 0);
    const repo = path.join(temporary, 'project');
    assert.equal(spawnSync('git', ['init', '-q', repo]).status, 0);
    const result = run([
      'setup-mcp', '--skills-dir', skills, '--cwd', repo, '--dry-run',
    ], { env: { ...process.env, HOME: temporary, COPILOT_HOME: path.join(temporary, '.copilot') } });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /Would update/);
    assert.match(result.stdout, /No tool approval granted/);
  } finally {
    rmSync(temporary, { recursive: true });
  }
});

test('uninstall accepts cleanup preview options and does not delete the skill', () => {
  const temporary = mkdtempSync(path.join(tmpdir(), 'remind-me-again-uninstall-'));
  try {
    const skills = path.join(temporary, 'skills');
    assert.equal(run(['install', '--skills-dir', skills]).status, 0);
    const result = run([
      'uninstall', '--skills-dir', skills, '--cwd', temporary, '--global', '--dry-run',
    ], { env: { ...process.env, HOME: temporary, COPILOT_HOME: path.join(temporary, '.copilot') } });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /Would remove\/update/);
    assert.ok(existsSync(path.join(skills, 'remind-me-again/SKILL.md')));
  } finally {
    rmSync(temporary, { recursive: true });
  }
});
