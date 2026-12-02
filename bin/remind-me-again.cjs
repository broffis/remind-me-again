#!/usr/bin/env node

const { spawnSync } = require('node:child_process');
const path = require('node:path');

const usage = `Usage: remind-me-again <install|update> [--skills-dir <directory>]
       remind-me-again uninstall [--cwd <directory>] [--global] [--dry-run] [--skills-dir <directory>]
       remind-me-again setup-mcp [--cwd <directory>] [--skills-dir <directory>] [--approve] [--dry-run]
       remind-me-again migrate-launcher [--cwd <directory>] [--skills-dir <directory>] [--global] [--dry-run]
       remind-me-again launch [--skills-dir <directory>] [--] [Copilot options...]
       remind-me-again settings [--cwd <directory>]

Installs the bundled Copilot skill using Python 3.9+ on macOS or Linux.
Install/update never change automation settings.
setup-mcp explicitly enables project MCP autosave using the installed skill.
migrate-launcher previews or removes recognized registrations; close Copilot first.
Migration needs the launcher installed and may disable automation in normal Copilot sessions.
--global migration affects all projects.
launch starts Copilot with project-bound automation.
--approve saves only this repository's checkpoint lookup/save and settings permissions; close Copilot first.
Uninstall removes current project setup/approvals; --global also removes global setup.
Saved summaries are preserved. Close Copilot before uninstalling.
settings lists automation settings and MCP configuration without changing files.
`;

function main(args) {
  if (args.length === 1 && ['--help', '-h'].includes(args[0])) {
    process.stdout.write(usage);
    return 0;
  }

  const [action, ...options] = args;
  const setup = action === 'setup-mcp';
  const migration = action === 'migrate-launcher';
  const launch = action === 'launch';
  const settings = action === 'settings';
  const validAction = ['install', 'update', 'uninstall', 'setup-mcp', 'migrate-launcher', 'launch', 'settings'].includes(action);
  let validOptions = options.length === 0 || (
    options.length === 2 && options[0] === '--skills-dir'
    && options[1].length > 0 && !options[1].startsWith('-')
  );
  let skillsDirectory = path.join(require('node:os').homedir(), '.copilot', 'skills');
  const setupOptions = [];
  if (launch) {
    validOptions = true;
    let index = 0;
    if (options[index] === '--skills-dir') {
      if (!options[index + 1] || options[index + 1].startsWith('-')) {
        validOptions = false;
      } else {
        skillsDirectory = path.resolve(options[index + 1]);
        index += 2;
      }
    }
    if (options[index] === '--') index++;
    setupOptions.push(...options.slice(index));
  } else {
    validOptions = true;
    const seen = new Set();
    for (let i = 0; i < options.length; i++) {
      const option = options[i];
      if (seen.has(option)) { validOptions = false; break; }
      seen.add(option);
      const flags = setup ? ['--approve', '--dry-run']
        : action === 'uninstall' || migration ? ['--global', '--dry-run'] : [];
      if (flags.includes(option)) {
        setupOptions.push(option);
      } else if ((settings ? ['--cwd']
        : setup || migration || action === 'uninstall' ? ['--cwd', '--skills-dir']
          : ['--skills-dir']).includes(option)
        && options[i + 1] && !options[i + 1].startsWith('-')) {
        const value = options[++i];
        if (option === '--skills-dir') {
          skillsDirectory = path.resolve(value);
          if (!setup && !migration) setupOptions.push(option, value);
        }
        else setupOptions.push(option, value);
      } else { validOptions = false; break; }
    }
  }
  if (!validAction || !validOptions) {
    process.stderr.write(usage);
    return 2;
  }
  if (!['darwin', 'linux'].includes(process.platform)) {
    process.stderr.write('Requires Python 3.9+ on macOS or Linux.\n');
    return 1;
  }

  const installer = launch
    ? path.join(skillsDirectory, 'remind-me-again', 'scripts', 'launcher.py')
    : setup || migration
    ? path.join(skillsDirectory, 'remind-me-again', 'scripts', 'setup_mcp.py')
    : settings ? path.resolve(__dirname, '..', 'remind-me-again/scripts/autosave.py')
    : path.resolve(__dirname, '..', 'install.py');
  if ((setup || migration || launch) && !require('node:fs').existsSync(installer)) {
    process.stderr.write(`Install/update the skill before running ${action}.\n`);
    return 1;
  }
  const pythonArgs = ['-B', installer];
  if (settings) {
    pythonArgs.push('status', '--format', 'text');
  } else if (migration) {
    pythonArgs.push('--migrate-launcher');
  } else if (!setup && !launch && action !== 'install') {
    pythonArgs.push(`--${action}`);
  }
  pythonArgs.push(...setupOptions);
  const result = spawnSync('python3', pythonArgs, { stdio: 'inherit' });
  if (result.error) {
    const message = result.error.code === 'ENOENT'
      ? 'Python 3.9+ is required. Install it and ensure python3 is on PATH.'
      : `Could not start Python: ${result.error.message}`;
    process.stderr.write(`${message}\n`);
    return 1;
  }
  if (result.signal) {
    process.stderr.write(`Installer interrupted by ${result.signal}.\n`);
    return 1;
  }
  return result.status;
}

process.exitCode = main(process.argv.slice(2));
