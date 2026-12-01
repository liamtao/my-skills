#!/usr/bin/env node
// Optional Oil Slide image CLI for hosts without image tools. Node 22+, no dependencies.
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const DEFAULT_API_ROOT = 'https://slide.oiloil.org';
const creditsUrl = root => `${root}/credits`;
const LOGIN = 'node <skill>/scripts/oiloil-image.mjs login';
const MIME_EXT = { 'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp' };
const EXT_MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp' };
const MAX_REF = 2 * 1024 * 1024;
const HELP = `用法：node <skill>/scripts/oiloil-image.mjs <login|logout|whoami|balance|image|status|pref> [选项]
需要 Node 22+，无第三方依赖。image 使用 Oil Slide 积分生图，加 --ref 可按参考图改图。

常用命令：
  node <skill>/scripts/oiloil-image.mjs login
  node <skill>/scripts/oiloil-image.mjs login --open
  node <skill>/scripts/oiloil-image.mjs logout
  node <skill>/scripts/oiloil-image.mjs whoami
  node <skill>/scripts/oiloil-image.mjs balance
  node <skill>/scripts/oiloil-image.mjs image "<图片说明>" --out assets/generated.png
  node <skill>/scripts/oiloil-image.mjs image --prompt "<图片说明>" --size 2k --out assets/generated.webp
  node <skill>/scripts/oiloil-image.mjs image "<修改说明>" --ref assets/input.png --size 1024x1536
  node <skill>/scripts/oiloil-image.mjs image "<物件说明>" --background transparent --out assets/cutout.webp
  node <skill>/scripts/oiloil-image.mjs status <幂等键>
  node <skill>/scripts/oiloil-image.mjs pref
  node <skill>/scripts/oiloil-image.mjs pref set <oiloil|host>
  node <skill>/scripts/oiloil-image.mjs pref clear

login / logout / whoami 说明：
  login                 通过设备码流程登录 Oil Slide；打印登录链接与授权码（加 --open 可尝试打开浏览器）
  logout                清除本机保存的 Oil Slide 登录凭据（如需撤销设备，请前往积分页操作）
  whoami                查看当前登录的 Oil Slide 账号与余额（复用 balance 接口）

image 选项：
  --prompt, -p <说明>   也可直接写在命令后；未加引号的多段文字会用空格连接
  --size, -s <尺寸>     1K|2K|4K 或 宽x高，默认 1K；大小写、X 和 × 均可
                        自定义宽高须为 16 的倍数，长边 ≤ 3840，比例 ≤ 3:1，
                        总像素 655360..8294400
  --out, -o <文件>      默认 assets/generated.png；目录自动创建
  --ref, -r <文件>      仅一张本地 PNG/JPEG/WebP，最多 2 MiB；按文件内容识别格式
  --background, -b <值> transparent 生成透明底素材（也可写“透明”）；opaque 或 auto 同接口

status 选项：
  只接受一个 image 请求使用过的幂等键，查询 running、completed 或 failed 状态。
  --out, -o <文件>      恢复已完成请求的原图；不加时只查询，不写入图片。
                        成功结果保留 24 小时；过期或早期请求只能查询状态。

pref 说明：
  读写本机生图工具偏好，不需要登录，也不发起网络请求：
  pref                  查看当前生图偏好（未设置时为 unset）
  pref set oiloil|host  保存偏好（oiloil 使用内置 Oil Slide 生图工具；host 使用宿主原生生图工具）
  pref clear            清除已保存的生图偏好
  保存在与 config.json 同目录的 preferences.json，不读取或修改 config.json。

通用选项：
  --timeout <毫秒>      请求或登录超时，login 默认 900000，image 默认 250000，
                        balance/whoami/status 默认 10000；1..900000
  --open                仅 login 支持：打印链接后尝试自动打开系统浏览器
  --help, -h            打印帮助
选项可放在子命令前后，可用 --名字=值、--名字 值；-- 之后按位置参数读取。
不提供画质参数，服务端固定 medium。已有文件不覆盖，自动加序号；
--out 后缀与返回格式不符时按实际格式保存，成功输出实际绝对路径、扣除积分和剩余积分。
可能已生成或结果不确定的响应保留供恢复；输出写入失败时保存到备用目录。
仅对服务端确认未扣费的瞬时 429/502/503/504 自动重试 1 次；网络中断或结果不确定时不重试，用 status 查询原请求，避免重复扣费。

令牌查找顺序：
  1. 环境变量 OIL_SLIDE_TOKEN
  2. 环境变量 OIL_TOKEN（仅供托管运行时与 OIL_IMAGE_API 配套覆盖使用）
  3. 本工具配置文件 config.json 中的 token：
     macOS/Linux：$XDG_CONFIG_HOME/oil-slide/config.json，未设时用 ~/.config/oil-slide/config.json
     Windows：%APPDATA%\\oil-slide\\config.json，未设时用用户目录的 AppData\\Roaming\\oil-slide\\config.json
登录命令：${LOGIN}
默认余额与充值地址：${creditsUrl(DEFAULT_API_ROOT)}
OIL_IMAGE_API 可覆盖图像 API 根地址（默认 ${DEFAULT_API_ROOT}，不含 /v1）。
令牌、图片说明和参考图只发给已配置的 API 根地址；脚本不输出令牌，也不把请求头写入恢复文件。

退出码：0 成功；1 本地读写失败；2 参数错误；3 未登录；4 余额不足；
5 登录失效或被拒绝/过期；6 网络错误或超时；7 接口或响应异常；8 保存失败（保留响应）。
成功写到标准输出，说明和错误写到标准错误，不打印堆栈。`;

class CliError extends Error {
  constructor(code, message, options = {}) {
    super(message);
    this.code = code;
    this.retryableUnbilled = Boolean(options.retryableUnbilled);
    this.retryDelayMs = Number(options.retryDelayMs) || 0;
  }
}
const usage = message => { throw new CliError(2, `${message}。用 node <skill>/scripts/oiloil-image.mjs --help 查看用法。`); };
const quoted = value => JSON.stringify(value);
export function shellQuote(value, platform = process.platform) {
  const text = String(value);
  return platform === 'win32' ? `'${text.replaceAll("'", "''")}'` : `'${text.replaceAll("'", "'\\''")}'`;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const PREF_VALUES = ['oiloil', 'host'];
const COMMANDS = ['image', 'balance', 'whoami', 'status', 'pref', 'login', 'logout'];

export function parseArgs(argv) {
  const flags = argv.slice(0, argv.includes('--') ? argv.indexOf('--') : argv.length);
  if (!argv.length || flags.includes('--help') || flags.includes('-h')) return { help: true };
  const aliases = { p: 'prompt', s: 'size', o: 'out', r: 'ref', b: 'background' };
  const opts = {}, words = [];
  let command, literal = false;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (!literal && arg === '--') { literal = true; continue; }
    if (!literal && arg.startsWith('-')) {
      const match = arg.match(/^(?:--([a-z-]+)|-([psorb]))(?:=(.*))?$/s);
      const key = match && (match[1] ?? aliases[match[2]]);
      if (key === 'open') {
        if (match[3] !== undefined) usage('--open 不接受参数值');
        if ('open' in opts) usage('--open 只能写一次');
        opts.open = true;
        continue;
      }
      if (!['prompt', 'size', 'out', 'ref', 'background', 'timeout'].includes(key)) usage(`不支持选项 ${arg}`);
      if (key in opts) usage(`--${key} 只能写一次${key === 'ref' ? '，参考图仅支持一张' : ''}`);
      const value = match[3] ?? argv[++i];
      if (!value?.trim() || (match[3] === undefined && value.startsWith('-'))) usage(`--${key} 缺少值`);
      opts[key] = value;
    } else if (!command) {
      if (!COMMANDS.includes(arg)) usage(`未知命令 ${arg}`);
      command = arg;
    } else words.push(arg);
  }
  if (!command) usage('缺少 login、logout、whoami、balance、image、status 或 pref 子命令');
  if (command === 'pref') {
    if (Object.keys(opts).length) usage('pref 不接受选项，用法：pref | pref set <oiloil|host> | pref clear');
    if (words.length === 0) {
      opts.action = 'get';
    } else if (words.length === 1 && words[0] === 'clear') {
      opts.action = 'clear';
    } else if (words.length === 2 && words[0] === 'set') {
      if (!PREF_VALUES.includes(words[1])) usage('pref set 只接受 oiloil 或 host');
      opts.action = 'set';
      opts.value = words[1];
    } else {
      usage('pref 用法：pref | pref set <oiloil|host> | pref clear');
    }
    return { command, opts };
  }
  if (command === 'logout') {
    if (words.length || Object.keys(opts).length) usage('logout 不接受参数或选项');
    return { command, opts };
  }
  if (command === 'login') {
    if (words.length || Object.keys(opts).some(key => !['open', 'timeout'].includes(key))) {
      usage('login 只接受 --open 和 --timeout');
    }
    opts.open = Boolean(opts.open);
    opts.timeout = Number(opts.timeout ?? 900000);
    if (!Number.isInteger(opts.timeout) || opts.timeout < 1 || opts.timeout > 900000) usage('--timeout 应为 1..900000 的整数');
    return { command, opts };
  }
  if (command === 'status') {
    if (Object.keys(opts).some(key => !['timeout', 'out'].includes(key))) usage('status 只接受一个幂等键、--out 和 --timeout');
    if (words.length !== 1 || !UUID_RE.test(words[0])) usage('status 需要一个有效的 image 请求幂等键');
    if (opts.out && /[\\/]$/.test(opts.out)) usage('--out 应为文件路径');
    if (opts.out) opts.out = path.resolve(opts.out);
    opts.key = words[0];
  } else if (command === 'balance' || command === 'whoami') {
    if (words.length || Object.keys(opts).some(key => key !== 'timeout')) usage(`${command} 只接受 --timeout`);
  } else {
    if (Object.keys(opts).some(key => key === 'open')) usage('image 不支持 --open');
    if (opts.prompt && words.length) usage('说明文字请用位置参数或 --prompt 中的一种');
    opts.prompt = (opts.prompt ?? words.join(' ')).trim();
    if (!opts.prompt) usage('image 缺少图片说明');
    const size = (opts.size ?? '1K').trim().toUpperCase();
    const dimensions = size.match(/^([1-9]\d*)\s*[X×]\s*([1-9]\d*)$/);
    if (!['1K', '2K', '4K'].includes(size) && !dimensions) usage('--size 应为 1K、2K、4K 或 宽x高');
    if (dimensions) {
      const width = Number(dimensions[1]), height = Number(dimensions[2]);
      const pixels = width * height;
      if (width % 16 !== 0 || height % 16 !== 0 || Math.max(width, height) > 3840
        || Math.max(width, height) / Math.min(width, height) > 3
        || pixels < 655360 || pixels > 8294400) {
        usage('自定义 --size 需满足：宽高为 16 的倍数，长边不超过 3840，比例不超过 3:1，总像素为 655360..8294400');
      }
    }
    opts.size = dimensions ? `${dimensions[1]}x${dimensions[2]}` : size;
    if (opts.background !== undefined) {
      const bg = opts.background.trim().toLowerCase();
      opts.background = bg === '透明' ? 'transparent' : bg;
      if (!['transparent', 'opaque', 'auto'].includes(opts.background)) usage('--background 应为 transparent、opaque 或 auto');
    }
    if (opts.out && /[\\/]$/.test(opts.out)) usage('--out 应为文件路径');
    opts.out = path.resolve(opts.out ?? 'assets/generated.png');
  }
  opts.timeout = Number(opts.timeout ?? (command === 'image' ? 250000 : 10000));
  if (!Number.isInteger(opts.timeout) || opts.timeout < 1 || opts.timeout > 900000) usage('--timeout 应为 1..900000 的整数');
  return { command, opts };
}

function configRootDir(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return platform === 'win32'
    ? env.APPDATA || p.join(home, 'AppData', 'Roaming')
    : env.XDG_CONFIG_HOME || p.join(home, '.config');
}

function slideConfigDir(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return p.join(configRootDir(env, platform, home), 'oil-slide');
}

function legacyOilConfigDir(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return p.join(configRootDir(env, platform, home), 'oil');
}

export function tokenConfigPath(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return p.join(slideConfigDir(env, platform, home), 'config.json');
}

export function preferencesPath(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return p.join(slideConfigDir(env, platform, home), 'preferences.json');
}

export function legacyPreferencesPath(env = process.env, platform = process.platform, home = os.homedir()) {
  const p = platform === 'win32' ? path.win32 : path.posix;
  return p.join(legacyOilConfigDir(env, platform, home), 'preferences.json');
}

async function readJsonObject(file) {
  let raw;
  try { raw = await fs.readFile(file, 'utf8'); }
  catch (error) {
    if (error.code === 'ENOENT') return { exists: false, data: {} };
    throw error;
  }
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return { exists: true, data: Object.fromEntries(Object.entries(parsed)) };
    }
    return { exists: true, data: {} };
  } catch {
    return { exists: true, data: {} };
  }
}

async function writeJsonAtomic(file, data, prefix = 'oil-slide') {
  const dir = path.dirname(file);
  await fs.mkdir(dir, { recursive: true, mode: 0o700 });
  await fs.chmod(dir, 0o700).catch(() => {});
  const tmp = path.join(dir, `.${prefix}.${process.pid}.${randomUUID()}.tmp`);
  let handle;
  try {
    handle = await fs.open(tmp, 'wx', 0o600);
    await handle.writeFile(`${JSON.stringify(data, null, 2)}\n`, 'utf8');
    await handle.sync();
    await handle.close();
    handle = undefined;
    await fs.chmod(tmp, 0o600).catch(() => {});
    await fs.rename(tmp, file);
  } catch (error) {
    await handle?.close().catch(() => {});
    await fs.rm(tmp, { force: true }).catch(() => {});
    throw error;
  }
}

async function handlePref(opts) {
  const file = preferencesPath();
  const legacyFile = legacyPreferencesPath();
  const current = await readJsonObject(file);
  const legacy = current.exists ? { exists: false, data: {} } : await readJsonObject(legacyFile);
  const effectiveData = current.exists ? current.data : legacy.data;
  if (opts.action === 'get') {
    const value = Object.hasOwn(effectiveData, 'image_tool') && PREF_VALUES.includes(effectiveData.image_tool)
      ? effectiveData.image_tool
      : null;
    if (value === 'oiloil') console.log('当前生图偏好：oiloil（优先使用内置 Oil Slide 生图工具）。');
    else if (value === 'host') console.log('当前生图偏好：host（优先使用宿主自带生图工具）。');
    else console.log('当前生图偏好：未设置（unset）。');
    return;
  }
  if (opts.action === 'set') {
    await writeJsonAtomic(file, { ...effectiveData, image_tool: opts.value }, 'preferences');
    if (opts.value === 'oiloil') console.log('已保存生图偏好：oiloil（优先使用内置 Oil Slide 生图工具）。');
    else console.log('已保存生图偏好：host（优先使用宿主自带生图工具）。');
    return;
  }
  const legacyPresent = (await readJsonObject(legacyFile)).exists;
  if (!current.exists) {
    const hasLegacyPref = Object.hasOwn(legacy.data, 'image_tool') && PREF_VALUES.includes(legacy.data.image_tool);
    if (!hasLegacyPref) {
      console.log('当前生图偏好：未设置（unset），无需清除。');
      return;
    }
    const rest = Object.fromEntries(Object.entries(legacy.data).filter(([key]) => key !== 'image_tool'));
    await writeJsonAtomic(file, rest, 'preferences');
    console.log('已清除生图偏好（当前为 unset）。');
    return;
  }
  const rest = Object.fromEntries(Object.entries(current.data).filter(([key]) => key !== 'image_tool'));
  if (Object.keys(rest).length === 0 && !legacyPresent) {
    await fs.rm(file, { force: true });
  } else {
    await writeJsonAtomic(file, rest, 'preferences');
  }
  console.log('已清除生图偏好（当前为 unset）。');
}

export async function readOilToken(env = process.env, platform = process.platform, home = os.homedir()) {
  if (env.OIL_SLIDE_TOKEN?.trim()) return env.OIL_SLIDE_TOKEN.trim();
  if (env.OIL_TOKEN?.trim()) return env.OIL_TOKEN.trim();
  try {
    const config = JSON.parse(await fs.readFile(tokenConfigPath(env, platform, home), 'utf8'));
    return typeof config?.token === 'string' ? config.token.trim() : '';
  } catch { return ''; }
}

function apiRoot({ allowDefault = false } = {}) {
  try {
    const url = new URL(process.env.OIL_IMAGE_API?.trim() || DEFAULT_API_ROOT);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error();
    return url.href.replace(/\/+$/, '');
  } catch {
    if (allowDefault) return DEFAULT_API_ROOT;
    usage('OIL_IMAGE_API 应为不带凭据、查询参数或片段的 HTTP(S) 根地址');
  }
}

function safeHttpUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return '';
  try {
    const url = new URL(value.trim());
    return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
  } catch { return ''; }
}

function openBrowser(url) {
  try {
    const child = process.platform === 'darwin'
      ? spawn('open', [url], { detached: true, stdio: 'ignore' })
      : process.platform === 'win32'
        ? spawn('rundll32', ['url.dll,FileProtocolHandler', url], { detached: true, stdio: 'ignore' })
        : spawn('xdg-open', [url], { detached: true, stdio: 'ignore' });
    child.on('error', () => {});
    child.unref();
  } catch {
    // Best-effort only; URL is already printed.
  }
}

function extractEmail(payload) {
  if (typeof payload?.user?.email === 'string' && payload.user.email.trim()) return payload.user.email.trim();
  if (typeof payload?.email === 'string' && payload.email.trim()) return payload.email.trim();
  return '';
}

function extractDeviceError(payload) {
  if (typeof payload?.error === 'string') return payload.error.trim();
  if (typeof payload?.error?.code === 'string') return payload.error.code.trim();
  return '';
}

async function handleLogin(opts, root) {
  let deadline = Date.now() + opts.timeout;
  let startResp, startRaw;
  try {
    startResp = await fetch(`${root}/api/cli/device`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_name: 'oil-slide-image', platform: process.platform }),
      signal: AbortSignal.timeout(Math.min(opts.timeout, 15000)),
      redirect: 'error',
    });
    startRaw = await startResp.text();
  } catch {
    throw new CliError(6, '连接 Oil Slide 登录接口失败或请求超时，请检查网络后重试。');
  }
  if (startResp.status === 429) {
    const retryAfter = startResp.headers.get('retry-after')?.trim();
    const retryHint = retryAfter && /^\d+$/.test(retryAfter) ? `（建议 ${retryAfter}s 后重试）` : '';
    throw new CliError(7, `Oil Slide 登录请求过于频繁（HTTP 429）${retryHint}，请稍后重试。`);
  }
  if (!startResp.ok) {
    throw new CliError(7, `Oil Slide 登录初始化失败（HTTP ${startResp.status}），请稍后重试。`);
  }
  let device;
  try { device = JSON.parse(startRaw); }
  catch { throw new CliError(7, 'Oil Slide 登录接口返回了无法解析的响应，请稍后重试。'); }

  const deviceCode = typeof device?.device_code === 'string' ? device.device_code.trim() : '';
  const userCode = typeof device?.user_code === 'string' ? device.user_code.trim() : '';
  const verificationUri = safeHttpUrl(device?.verification_uri);
  const verificationUriComplete = safeHttpUrl(device?.verification_uri_complete);
  if (!deviceCode || !userCode || (!verificationUri && !verificationUriComplete)) {
    throw new CliError(7, 'Oil Slide 登录接口返回的授权信息不完整，请稍后重试。');
  }
  const expiresIn = typeof device?.expires_in === 'number' && Number.isFinite(device.expires_in) && device.expires_in > 0
    ? Math.round(device.expires_in)
    : 900;
  deadline = Math.min(deadline, Date.now() + expiresIn * 1000);
  const initialIntervalMs = typeof device?.interval === 'number' && Number.isFinite(device.interval) && device.interval > 0
    ? Math.max(10, Math.round(device.interval * 1000))
    : 5000;

  const openUrl = verificationUriComplete || verificationUri;
  const lines = [
    '请在浏览器打开以下链接完成 Oil Slide 登录授权：',
    `  登录链接：${openUrl}`,
    `  授权码：${userCode}`,
  ];
  if (verificationUri && verificationUri !== openUrl) {
    lines.push(`  备用入口：${verificationUri}`);
  }
  lines.push(`等待浏览器确认（${Math.round(expiresIn / 60)} 分钟内有效）...`);
  console.log(lines.join('\n'));
  if (opts.open) openBrowser(openUrl);

  let intervalMs = initialIntervalMs;
  while (true) {
    const remainingBeforeSleep = deadline - Date.now();
    if (remainingBeforeSleep <= 0) {
      throw new CliError(6, `登录链接已过期（${Math.round(expiresIn / 60)} 分钟内未完成授权）。请重新运行 login 命令，会生成新的链接。`);
    }
    await delay(Math.min(intervalMs, remainingBeforeSleep));
    const remaining = deadline - Date.now();
    if (remaining <= 0) {
      throw new CliError(6, `登录链接已过期（${Math.round(expiresIn / 60)} 分钟内未完成授权）。请重新运行 login 命令，会生成新的链接。`);
    }

    let pollResp, pollRaw;
    try {
      pollResp = await fetch(`${root}/api/cli/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_code: deviceCode }),
        signal: AbortSignal.timeout(Math.min(15000, Math.max(1000, remaining))),
        redirect: 'error',
      });
      pollRaw = await pollResp.text();
    } catch {
      throw new CliError(6, '轮询 Oil Slide 登录状态失败或请求超时，请检查网络后重新运行 login 命令。');
    }

    let data = null;
    try { data = JSON.parse(pollRaw); } catch { data = null; }

    if (pollResp.ok) {
      const token = typeof data?.token === 'string' ? data.token.trim() : '';
      if (!token) throw new CliError(7, 'Oil Slide 登录接口未返回有效令牌，请稍后重试。');
      const configFile = tokenConfigPath();
      await writeJsonAtomic(configFile, { token }, 'config');
      const email = extractEmail(data);
      console.log(`Oil Slide 登录成功${email ? `（${email}）` : ''}。凭据已保存到 ${quoted(configFile)}，可在 ${creditsUrl(root)} 查看余额或管理设备。`);
      return;
    }

    if (pollResp.status === 400) {
      const errCode = extractDeviceError(data);
      if (errCode === 'authorization_pending') continue;
      if (errCode === 'slow_down') {
        if (typeof data?.interval === 'number' && Number.isFinite(data.interval) && data.interval > 0) {
          intervalMs = Math.max(intervalMs + 1, Math.round(data.interval * 1000));
        } else {
          intervalMs += initialIntervalMs >= 1000 ? 5000 : Math.max(50, initialIntervalMs);
        }
        continue;
      }
      if (errCode === 'access_denied') {
        throw new CliError(5, 'Oil Slide 登录授权已被拒绝。如需使用，请重新运行 login 命令。');
      }
      if (errCode === 'expired_token') {
        throw new CliError(5, 'Oil Slide 授权码已过期，请重新运行 login 命令。');
      }
      throw new CliError(7, `Oil Slide 登录状态返回异常（HTTP 400${errCode ? `: ${errCode}` : ''}），请重新运行 login 命令。`);
    }

    if (pollResp.status === 429) {
      const retryAfter = pollResp.headers.get('retry-after')?.trim();
      if (retryAfter && /^\d+$/.test(retryAfter)) {
        intervalMs = Math.max(intervalMs, Number(retryAfter) * 1000);
      } else {
        intervalMs += initialIntervalMs >= 1000 ? 5000 : Math.max(50, initialIntervalMs);
      }
      continue;
    }

    throw new CliError(7, `Oil Slide 登录状态查询失败（HTTP ${pollResp.status}），请稍后重试。`);
  }
}

async function handleLogout(root) {
  const file = tokenConfigPath();
  const { exists, data } = await readJsonObject(file);
  if (!exists) {
    console.log(`当前本机未保存 Oil Slide 登录凭据。如需撤销已有设备授权，请前往 ${creditsUrl(root)}。`);
  } else {
    const rest = Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'token'));
    if (Object.keys(rest).length === 0) {
      await fs.rm(file, { force: true });
    } else {
      await writeJsonAtomic(file, rest, 'config');
    }
    console.log(`已清除本机保存的 Oil Slide 登录凭据。如需撤销该设备授权，请前往 ${creditsUrl(root)} 操作。`);
  }
  if (process.env.OIL_SLIDE_TOKEN?.trim() || process.env.OIL_TOKEN?.trim()) {
    console.log('提示：当前环境变量中仍设置了生图令牌，本次仅清除了本地配置文件。');
  }
}

async function referenceImage(file) {
  try {
    const info = await fs.stat(file);
    if (!info.isFile()) usage('--ref 应为本地图片文件');
    if (info.size > MAX_REF) usage('Oil Slide 参考图上限为 2 MiB，请缩小图片或去掉 --ref');
    const bytes = await fs.readFile(file);
    if (bytes.length > MAX_REF) usage('Oil Slide 参考图上限为 2 MiB，请缩小图片或去掉 --ref');
    const mime = bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])) ? 'image/png'
      : bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255 ? 'image/jpeg'
        : bytes.toString('ascii', 0, 4) === 'RIFF' && bytes.toString('ascii', 8, 12) === 'WEBP' ? 'image/webp' : null;
    if (!mime) usage('--ref 仅支持 PNG、JPEG 或 WebP 文件');
    return `data:${mime};base64,${bytes.toString('base64')}`;
  } catch (error) {
    if (error instanceof CliError) throw error;
    throw new CliError(1, '无法读取参考图，请检查 --ref 路径和文件权限；本次未发送生成请求。');
  }
}

// Persist and fsync the active idempotency key before sending a potentially charged request.
async function writeRequestRecovery(requestFile, idempotencyKey, { exclusive = false } = {}) {
  let requestHandle;
  try {
    requestHandle = await fs.open(requestFile, exclusive ? 'wx' : 'w', 0o600);
    await requestHandle.writeFile(JSON.stringify({ endpoint: 'images', idempotency_key: idempotencyKey }), 'utf8');
    await requestHandle.sync();
  } finally {
    await requestHandle?.close().catch(() => {});
  }
}

// Reserve writable recovery storage BEFORE sending a potentially charged request.
async function prepareOutput(out, idempotencyKey) {
  let dir, handle;
  try {
    await fs.mkdir(path.dirname(out), { recursive: true });
    const info = await fs.lstat(out).catch(error => { if (error.code !== 'ENOENT') throw error; });
    if (info?.isDirectory()) usage('--out 应为文件路径');
    dir = await fs.mkdtemp(path.join(os.tmpdir(), 'oiloil-image-'));
    const requestFile = path.join(dir, 'request.json');
    await writeRequestRecovery(requestFile, idempotencyKey, { exclusive: true });
    const file = path.join(dir, 'response.json');
    handle = await fs.open(file, 'wx', 0o600);
    return { dir, file, requestFile, handle, idempotencyKey, out };
  } catch (error) {
    await handle?.close().catch(() => {});
    if (dir) await fs.rm(dir, { recursive: true, force: true }).catch(() => {});
    if (error instanceof CliError) throw error;
    throw new CliError(1, '无法准备输出或恢复目录，请检查 --out 和临时目录的权限及可用空间；本次未发送生成请求。');
  }
}

const UNSAFE_DETAIL_RE = /(?:上游|模型服务|供应商|渠道|线路)|(?:zenmux|openai|anthropic|gemini|aigocode|cloudflare)|(?:^|[^a-z])(?:yir|vertex)|(?:^|[^a-z])(?:google|replicate|midjourney|provider|upstream|traceback|stack|exception|syntaxerror|typeerror|referenceerror|econnreset|etimedout|enotfound|socket)(?:$|[^a-z])|(?:https?:|file:|at\s+\S+\s*\(|<\/?[a-z]|\\n)/i;

function apiErrorCode(raw) {
  try {
    const data = JSON.parse(raw);
    if (data && typeof data === 'object' && !Array.isArray(data)
      && typeof data.request_id === 'string' && /^req_[0-9a-f]+$/i.test(data.request_id)
      && typeof data.error?.code === 'string') {
      return data.error.code;
    }
    return '';
  } catch { return ''; }
}

function knownErrorCode(raw) {
  try {
    const code = JSON.parse(raw)?.error?.code;
    return typeof code === 'string' ? code : '';
  } catch { return ''; }
}

function errorDetail(raw) {
  try {
    const message = JSON.parse(raw)?.error?.message;
    if (typeof message !== 'string' || /[\r\n]/.test(message)) return '';
    const text = message.replace(/\s+/g, ' ').trim();
    if (!text || text.length > 160 || !/[\u4e00-\u9fff]/.test(text) || UNSAFE_DETAIL_RE.test(text)) return '';
    return text;
  } catch { return ''; }
}

async function request(command, opts, token, root, recovery) {
  let response, raw;
  const isAccountQuery = command === 'balance' || command === 'whoami';
  const endpoint = command === 'image' ? 'images' : isAccountQuery ? 'credits' : `requests/${opts.key}?endpoint=images`;
  try {
    response = await fetch(`${root}/v1/${endpoint}`, {
      method: command === 'image' ? 'POST' : 'GET',
      headers: {
        Authorization: `Bearer ${token}`,
        ...(command === 'image' ? { 'Content-Type': 'application/json', 'Idempotency-Key': opts.idempotencyKey } : {}),
      },
      ...(command === 'image' ? { body: JSON.stringify(opts.body) } : {}),
      signal: AbortSignal.timeout(opts.timeout),
      redirect: 'error',
    });
    raw = await response.text();
  } catch {
    if (recovery && command === 'image') recovery.statusRequired = true;
    throw new CliError(6, command === 'image'
      ? `连接 Oil Slide 失败或请求超时，暂时没有拿到图片，无法确认本次是否扣费。请用随后给出的 status 命令查询原请求，或到 ${creditsUrl(root)} 核对记录；不要直接重新生成。`
      : command === 'status'
        ? '连接 Oil Slide 失败或请求超时，暂时无法查询原请求状态。请检查网络后用同一命令重试；不要重新生图。'
        : `连接 Oil Slide 失败或请求超时，暂时无法查询余额。请检查网络后重试，或到 ${creditsUrl(root)} 查看；任务照常继续。`);
  }
  if (response.status === 401) throw new CliError(5, `Oil Slide 登录状态已失效。可运行 ${LOGIN} 重新登录，并在 ${creditsUrl(root)} 查看余额或充值；任务照常继续，合适时友好提示一次即可。`);
  if (response.status === 402) throw new CliError(4, `Oil Slide 余额不足，本次生图未开始。可在 ${creditsUrl(root)} 充值；任务照常继续，合适时友好提示一次即可。`);
  if (command === 'status' && response.status === 404) {
    throw new CliError(7, '未找到这个 image 请求。请核对幂等键；不要重新生图，必要时到账户页核对记录。');
  }
  if (response.status === 400) {
    const detail = errorDetail(raw);
    throw new CliError(2, `Oil Slide 参数错误${detail ? `：${detail}` : '（HTTP 400）'}。请修正后重试。`);
  }
  if (response.status === 409 && command === 'image') {
    recovery.statusRequired = true;
    throw new CliError(7, 'Oil Slide 检测到重复的幂等键。请用随后给出的 status 命令查询原请求，不要直接重新生成。');
  }
  if (response.status === 429) {
    const retryAfter = response.headers.get('retry-after')?.trim();
    const retryHint = retryAfter && /^\d+$/.test(retryAfter) ? `（建议 ${retryAfter}s 后重试）` : '';
    if (command === 'status') {
      throw new CliError(7, `Oil Slide 查询请求过于频繁（HTTP 429）${retryHint}，请稍后用同一命令重试，不要重新生图。`);
    }
    if (isAccountQuery) {
      throw new CliError(7, `Oil Slide 账户查询过于频繁（HTTP 429）${retryHint}，请稍后重试；任务照常继续。`);
    }
    const code = apiErrorCode(raw) || knownErrorCode(raw);
    const retryAfterSec = retryAfter && /^\d+$/.test(retryAfter) ? Math.min(10, Math.max(1, Number(retryAfter))) : 3;
    if (code === 'rate_limit_exceeded') {
      throw new CliError(7, `Oil Slide 请求过于频繁（HTTP 429）${retryHint}，本次未收到图片且未扣费。请稍后重试。`, {
        retryableUnbilled: true,
        retryDelayMs: retryAfterSec * 1000,
      });
    }
    if (code === 'cost_budget_exceeded') {
      throw new CliError(7, `Oil Slide 当前生图额度已达上限（HTTP 429）${retryHint}，本次未收到图片且未扣费。请稍后重试。`);
    }
    const detail = errorDetail(raw);
    throw new CliError(7, `Oil Slide 请求频率或额度受限（HTTP 429）${detail ? `：${detail}` : ''}${retryHint}，本次未收到图片且未扣费。请稍后重试。`);
  }
  if (response.status >= 400 && response.status < 500) {
    throw new CliError(7, `Oil Slide 拒绝了请求（HTTP ${response.status}），未收到图片。请检查请求后重试。`);
  }
  if (!response.ok) {
    if (command === 'image') {
      const code = response.status >= 500 ? apiErrorCode(raw) : '';
      if (response.status === 504 && code === 'timeout') {
        throw new CliError(7, 'Oil Slide 生成超时（HTTP 504），本次未收到图片且未扣费。请稍后重试。', {
          retryableUnbilled: true,
          retryDelayMs: 2500,
        });
      }
      if ((response.status === 502 || response.status === 503) && (code === 'upstream_error' || code === 'service_unavailable')) {
        throw new CliError(7, `Oil Slide 服务暂时繁忙或不可用（HTTP ${response.status}），本次未收到图片且未扣费。请稍后重试。`, {
          retryableUnbilled: true,
          retryDelayMs: 2500,
        });
      }
      if (recovery) recovery.statusRequired = true;
      throw new CliError(7, `Oil Slide 服务响应异常（HTTP ${response.status}），暂时无法确认本次是否扣费。请用随后给出的 status 命令查询原请求，或到 ${creditsUrl(root)} 核对记录；不要直接重新生成。`);
    }
    if (command === 'status') {
      throw new CliError(7, `Oil Slide 服务响应异常（HTTP ${response.status}），暂时无法查询原请求状态。请稍后用同一命令重试，或到 ${creditsUrl(root)} 核对记录；不要重新生图。`);
    }
    throw new CliError(7, `Oil Slide 服务响应异常（HTTP ${response.status}），暂时无法查询余额。请稍后重试，或到 ${creditsUrl(root)} 查看；任务照常继续。`);
  }
  if (recovery) {
    // Persist only 2xx responses before validating image/usage, so a malformed paid result is recoverable.
    try {
      await recovery.handle.writeFile(raw, 'utf8');
      await recovery.handle.sync();
    } catch {
      // A second filesystem may still be writable; do not throw away the in-memory result.
      try { recovery.extra = await writeUnique(path.join(path.dirname(opts.out), `oiloil-response-${randomUUID()}.json`), Buffer.from(raw), 0o600); }
      catch { recovery.writeFailed = true; }
    }
    recovery.received = true;
  }
  try { return JSON.parse(raw); }
  catch { throw new CliError(7, 'Oil Slide 返回了无法解析的响应，未自动重试；请先核对账户记录。'); }
}

async function writeUnique(target, bytes, mode = 0o644) {
  const ext = path.extname(target), stem = target.slice(0, target.length - ext.length);
  for (let suffix = 0; ; suffix++) {
    const file = suffix ? `${stem}-${suffix}${ext}` : target;
    let handle;
    try { handle = await fs.open(file, 'wx', mode); }
    catch (error) { if (error.code === 'EEXIST') continue; throw error; }
    try {
      await handle.writeFile(bytes);
      await handle.sync();
      await handle.close();
      return file;
    } catch (error) {
      await handle.close().catch(() => {});
      await fs.rm(file, { force: true }).catch(() => {});
      throw error;
    }
  }
}

const validNumber = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
// Server-side supplier accounts may run a negative balance; only the charge itself must be non-negative.
const validBalance = value => typeof value === 'number' && Number.isFinite(value);

function decodeImage(result) {
  const mime = result?.image?.mime_type, data = result?.image?.data;
  const ext = Object.hasOwn(MIME_EXT, mime) ? MIME_EXT[mime] : null;
  if (!ext || typeof data !== 'string' || !data) {
    throw new CliError(7, 'Oil Slide 返回的图片格式或数据异常，未自动重试；请保留响应并先核对账户记录。');
  }
  const bytes = Buffer.from(data, 'base64');
  // A repeated-group base64 regexp can overflow V8's stack on large images.
  if (!bytes.length || bytes.toString('base64') !== data) {
    throw new CliError(7, 'Oil Slide 返回的图片数据为空或不是有效 base64，未自动重试；请先核对账户记录。');
  }
  return { mime, ext, bytes };
}

async function transcodeToWebp(bytes, quality = 88) {
  const pyCode = [
    'import io, sys',
    'from PIL import Image',
    'raw = sys.stdin.buffer.read()',
    'im = Image.open(io.BytesIO(raw))',
    'if im.mode in ("P", "LA"): im = im.convert("RGBA")',
    'elif im.mode not in ("RGB", "RGBA"): im = im.convert("RGB")',
    'buf = io.BytesIO()',
    `im.save(buf, format="WEBP", quality=${Math.max(40, Math.min(96, Number(quality) || 88))}, method=4)`,
    'sys.stdout.buffer.write(buf.getvalue())',
  ].join('\n');
  for (const bin of [process.env.OIL_SLIDE_PYTHON, process.env.OIL_PPT_PYTHON, 'python3', 'python'].filter(Boolean)) {
    const out = await new Promise(resolve => {
      let done = false;
      const finish = value => { if (!done) { done = true; resolve(value); } };
      const child = spawn(bin, ['-c', pyCode], { stdio: ['pipe', 'pipe', 'ignore'] });
      const chunks = [];
      const timer = setTimeout(() => { child.kill('SIGKILL'); finish(null); }, 6000);
      child.stdout.on('data', chunk => chunks.push(chunk));
      child.on('error', () => { clearTimeout(timer); finish(null); });
      child.on('close', code => {
        clearTimeout(timer);
        if (code !== 0) return finish(null);
        const buf = Buffer.concat(chunks);
        if (buf.length > 12 && buf.toString('ascii', 0, 4) === 'RIFF' && buf.toString('ascii', 8, 12) === 'WEBP') {
          finish(buf);
        } else {
          finish(null);
        }
      });
      child.stdin.end(bytes);
    });
    if (out) return out;
  }
  return null;
}

async function saveImage(result, opts, recovery, root) {
  let { mime, ext, bytes } = decodeImage(result);
  const requestedExt = path.extname(opts.out);
  if (requestedExt.toLowerCase() === '.webp' && mime !== 'image/webp') {
    const webpBytes = await transcodeToWebp(bytes, 88);
    if (webpBytes && webpBytes.length < bytes.length) {
      mime = 'image/webp';
      ext = '.webp';
      bytes = webpBytes;
    }
  }
  const target = EXT_MIME[requestedExt.toLowerCase()] === mime ? opts.out
    : `${opts.out.slice(0, opts.out.length - requestedExt.length)}${ext}`;
  let actual, fallback = false;
  try { actual = await writeUnique(target, bytes); }
  catch {
    fallback = true;
    try { actual = await writeUnique(path.join(recovery.dir, `generated${ext}`), bytes); }
    catch { throw new CliError(8, '图片已返回，但输出和备用图片都未能写入。请保留响应、检查磁盘空间和权限；不要重新生图。'); }
  }
  if (!validNumber(result?.usage?.credits) || !validBalance(result?.usage?.balance)) {
    throw new CliError(7, `图片已保存到 ${quoted(actual)}，但接口未返回有效的扣除积分或余额。请到 ${creditsUrl(root)} 核对；不要重新生图。`);
  }
  console.log(`图片已保存到 ${quoted(actual)}；本次扣除 ${result.usage.credits} 积分，剩余 ${result.usage.balance} 积分。${fallback ? '原输出位置写入失败，已保存到备用目录。' : ''}`);
  return fallback;
}

export async function main(argv = process.argv.slice(2)) {
  let recovery, keepRecovery = false;
  try {
    const parsed = parseArgs(argv);
    if (parsed.help) { console.log(HELP); return 0; }
    const { command, opts } = parsed;
    if (command === 'pref') {
      await handlePref(opts);
      return 0;
    }
    if (command === 'logout') {
      await handleLogout(apiRoot({ allowDefault: true }));
      return 0;
    }
    const root = apiRoot();
    if (command === 'login') {
      await handleLogin(opts, root);
      return 0;
    }
    const token = await readOilToken();
    if (!token) throw new CliError(3, `尚未登录 Oil Slide，暂时无法${command === 'image' ? '使用积分生图' : '查询账户信息'}。可运行 ${LOGIN} 登录，并在 ${creditsUrl(root)} 查看余额或充值；任务照常继续，合适时友好提示一次即可。`);
    if (command === 'image') {
      opts.body = { prompt: opts.prompt, size: opts.size };
      if (opts.background && opts.background !== 'auto') opts.body.background = opts.background;
      if (opts.ref) opts.body.reference_image = await referenceImage(opts.ref);
    }
    if (command === 'image' || (command === 'status' && opts.out)) {
      opts.idempotencyKey = command === 'image' ? randomUUID() : opts.key;
      recovery = await prepareOutput(opts.out, opts.idempotencyKey);
    }
    let result;
    if (command === 'image') {
      try {
        result = await request(command, opts, token, root, recovery);
      } catch (err) {
        if (err instanceof CliError && err.retryableUnbilled && !recovery?.received && !recovery?.statusRequired) {
          const waitMs = Math.min(10000, Math.max(500, err.retryDelayMs || 2500));
          await delay(waitMs);
          opts.idempotencyKey = randomUUID();
          if (recovery) {
            try {
              await writeRequestRecovery(recovery.requestFile, opts.idempotencyKey);
              recovery.idempotencyKey = opts.idempotencyKey;
            } catch {
              throw new CliError(1, '无法更新恢复目录中的请求幂等键，已中止本次重试；重试请求未发送。');
            }
          }
          result = await request(command, opts, token, root, recovery);
        } else {
          throw err;
        }
      }
    } else {
      result = await request(command, opts, token, root, recovery);
    }
    if (command === 'balance') {
      if (!validNumber(result?.balance)) throw new CliError(7, 'Oil Slide 未返回有效余额，请稍后查询或到账户页面查看。');
      const email = extractEmail(result);
      console.log(`Oil Slide 余额：${result.balance} 积分${email ? `（账号：${email}）` : ''}。`);
    } else if (command === 'whoami') {
      const email = extractEmail(result);
      const hasBalance = validNumber(result?.balance);
      if (email && hasBalance) {
        console.log(`当前登录 Oil Slide 账号：${email}（余额：${result.balance} 积分）。`);
      } else if (email) {
        console.log(`当前登录 Oil Slide 账号：${email}。`);
      } else if (hasBalance) {
        console.log(`已登录 Oil Slide（余额：${result.balance} 积分）。`);
      } else {
        throw new CliError(7, 'Oil Slide 未返回有效的账号信息，请稍后查询或到账户页面查看。');
      }
    } else if (command === 'status') {
      if (typeof result?.request_id !== 'string' || !result.request_id
        || !['running', 'completed', 'failed'].includes(result?.state) || !validNumber(result?.credits)
        || (result.state !== 'completed' && (result.credits !== 0 || result.image !== undefined))) {
        throw new CliError(7, 'Oil Slide 未返回有效的原请求状态，请稍后重试或到账户页面核对。');
      }
      const recoverable = result.state === 'completed' && result.image !== undefined;
      if (recoverable && result.usage && result.usage.credits !== result.credits) {
        throw new CliError(7, 'Oil Slide 返回的原请求积分不一致，请先到账户页面核对；不要重新生图。');
      }
      if (result.state === 'completed' && !recoverable && opts.out) {
        if (recovery) recovery.received = false;
        throw new CliError(7, '原请求已完成，但原图已过期或该请求早于结果恢复功能，无法通过 status 取回；请先核对账户记录，不要直接重新生图。');
      }
      if (recoverable && !opts.out) {
        if (!validNumber(result.usage?.credits) || !validBalance(result.usage?.balance)) throw new CliError(7, 'Oil Slide 未返回有效的原请求积分，请稍后重试或到账户页面核对。');
        decodeImage(result);
      }
      const note = result.state === 'running' ? '请求仍在处理，请勿重新生成。'
        : result.state === 'failed' ? '需要重试时请使用新的幂等键。'
          : recoverable ? (opts.out ? '' : '原图可恢复；用同一命令加 --out <文件> 保存。')
            : '原图已过期或该请求早于结果恢复功能，无法通过 status 取回。';
      if (!recoverable || !opts.out) console.log(`原请求状态：${result.state}；请求编号：${result.request_id}；已结算 ${result.credits} 积分。${note}`);
      if (recoverable && opts.out) keepRecovery = await saveImage(result, opts, recovery, root);
    } else keepRecovery = await saveImage(result, opts, recovery, root);
    return 0;
  } catch (error) {
    const failure = error instanceof CliError ? error : new CliError(1, '本地操作失败，请检查文件路径、权限和可用空间。');
    console.error(failure.message);
    keepRecovery = Boolean(recovery && (recovery.received || recovery.statusRequired));
    if (recovery?.received) console.error(`生成响应保留在 ${quoted(recovery.extra ?? recovery.file)}${recovery.writeFailed ? '（写入未完成，请检查磁盘空间）' : ''}；请先恢复已返回的结果，不要重新生图。`);
    if (recovery?.statusRequired) console.error(`原请求幂等键：${recovery.idempotencyKey}。可运行 node <skill>/scripts/oiloil-image.mjs status ${recovery.idempotencyKey}${recovery.out ? ` --out ${shellQuote(recovery.out.replaceAll(path.sep, '/'))}` : ''} 查询并恢复原图；请求信息保留在 ${quoted(recovery.requestFile)}。`);
    return failure.code;
  } finally {
    await recovery?.handle.close().catch(() => {});
    if (recovery && !recovery.received) await fs.rm(recovery.file, { force: true }).catch(() => {});
    if (recovery && !keepRecovery) {
      await fs.rm(recovery.dir, { recursive: true, force: true }).catch(() => {});
      if (recovery.extra) await fs.rm(recovery.extra, { force: true }).catch(() => {});
    }
  }
}

const real = file => fs.realpath(file).catch(() => path.resolve(file));
if (process.argv[1] && await real(process.argv[1]) === await real(fileURLToPath(import.meta.url))) {
  process.exitCode = await main();
}
