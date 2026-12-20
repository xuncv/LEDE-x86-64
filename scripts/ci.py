#!/usr/bin/env python3
"""Resolve upstream commits once. Only the disposable work/ copy gets candidate locks."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from urllib.parse import urlencode

REPOS = ('coolsnowwolf/lede', 'coolsnowwolf/luci', 'coolsnowwolf/packages',
         'coolsnowwolf/routing', 'fw876/helloworld')
WORK = Path('work')
SHA = r'[a-f0-9]{40}'
HASH = r'[a-f0-9]{64}'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def single(pattern, text):
    result = re.findall(pattern, text, re.M)
    require(len(result) == 1, f'Expected exactly one match for {pattern}')
    return result[0]


def kernel_version(root):
    return single(r'^' + HASH + r'  archives/linux-(6\.18\.\d+)\.tar\.xz$',
                  (root / 'SOURCES.sha256').read_text())


def pinned(root):
    text = (root / 'SOURCES.sha256').read_text()
    return {repo: single('^' + HASH + '  archives/' + repo.replace('/', '__') +
                         '-(' + SHA + r')\.tar\.gz$', text) for repo in REPOS}


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', path], timeout=45))


def summary(line):
    print(line)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            print(line, file=f)


def seen(job):
    # A skipped latest job in a successful run already matched a successful predecessor.
    base = 'repos/' + os.environ['GITHUB_REPOSITORY'] + '/actions'
    query = urlencode(dict(branch=os.environ['GITHUB_REF_NAME'], status='success',
                           head_sha=os.environ['GITHUB_SHA'], per_page=10))
    runs = api(f'{base}/workflows/build.yml/runs?{query}')['workflow_runs']
    for run in runs:
        jobs = api(f"{base}/runs/{run['id']}/jobs")['jobs']
        for old in jobs:
            if old['name'].startswith('latest-') and old['conclusion'] in ('success', 'skipped'):
                return old['name'] == job
    return False


def plan():
    mode = os.environ['MODE']
    require(mode in ('stable', 'latest'), 'Invalid mode')
    old = pinned(Path('.'))
    refs = old.copy()
    if mode == 'latest':
        refs = {repo: api(f'repos/{repo}/commits/HEAD')['sha'] for repo in REPOS}
    require(all(re.fullmatch(SHA, v) for v in refs.values()), 'Invalid GitHub commit')
    encoded = json.dumps(refs, sort_keys=True, separators=(',', ':'))
    job = mode + '-' + hashlib.sha256(encoded.encode()).hexdigest()[:20]
    skip = os.environ['GITHUB_EVENT_NAME'] == 'schedule' and (refs == old or seen(job))
    summary(f'### {job} — ' + ('unchanged; skipped' if skip else 'build'))
    for repo, rev in refs.items():
        summary(f'- [{repo} @ {rev}](https://github.com/{repo}/commit/{rev})' +
                (' (stable)' if old[repo] == rev else ' (updated)'))
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
        print(f'refs={encoded}\njob={job}\nbuild={str(not skip).lower()}', file=f)


def archive(repo, rev, members):
    owner, name = repo.split('/')
    path = WORK / 'archives' / f'{owner}__{name}-{rev}.tar.gz'
    url = f'https://codeload.github.com/{repo}/tar.gz/{rev}'
    subprocess.run(['curl', '-fsSL', '--retry', '3', '--proto', '=https', '--proto-redir',
                    '=https', '--connect-timeout', '20', '--max-time', '480', '-o', path, url], check=True)
    with tarfile.open(path, 'r:gz') as tar:
        require(tar.pax_headers.get('comment') == rev and tar.next().name == f'{name}-{rev}',
                f'Archive revision mismatch: {repo}')
        for rel in members:
            info = tar.getmember(f'{name}-{rev}/{rel}')
            require(info.isfile() and info.size < 512000, f'Unexpected upstream file: {rel}')
            members[rel] = tar.extractfile(info).read().decode()
    line = f'{digest(path)}  {path.relative_to(WORK).as_posix()}'
    if pinned(Path('.'))[repo] == rev:
        require(line in Path('SOURCES.sha256').read_text().splitlines(), f'Stable hash changed: {repo}')
    return line


def kernel_lock(target, recipe):
    require(single(r'^KERNEL_PATCHVER\s*:=\s*(\S+)$', target) == '6.18',
            'Kernel series changed; review the port manually')
    version = '6.18.' + single(r'^LINUX_VERSION-6\.18\s*=\s*\.(\d+)$', recipe)
    sha = single(r'^LINUX_KERNEL_HASH-' + re.escape(version) + r'\s*=\s*(' + HASH + ')$', recipe)
    require(int(version.split('.')[-1]) >= 66, 'Unexpected kernel downgrade')
    line = f'{sha}  archives/linux-{version}.tar.xz'
    if version == kernel_version(Path('.')):
        require(line in Path('SOURCES.sha256').read_text().splitlines(), 'Stable kernel hash changed')
    return line


def adguard_lock(agh, go):
    def field(text, name, pattern=HASH):
        return single(r'^[ \t]*' + name + r'[ \t]*:=[ \t]*(' + pattern + ')$', text)
    version = field(agh, 'PKG_VERSION', r'\d+\.\d+\.\d+')
    compiler = field(go, 'GO_VERSION_MAJOR_MINOR', r'\d+\.\d+') + '.' + field(go, 'GO_VERSION_PATCH', r'\d+')
    entries = {f'adguardhome-{version}.tar.gz': field(agh, 'PKG_HASH'),
               f'adguardhome_frontend-{version}.tar.gz': field(agh, 'HASH')}
    for key in re.findall(r'^(BOOTSTRAP(?:_\d+_\d+)?)_SOURCE:=', go, re.M):
        name = field(go, key + '_SOURCE', r'go[0-9.a-z-]+\.tar\.gz')
        require(name not in entries, 'Repeated bootstrap source')
        entries[name] = field(go, key + '_HASH')
    entries[f'go{compiler}.src.tar.gz'] = field(go, 'PKG_HASH')
    baseline = dict(line.split('  ')[::-1] for line in Path('ADGUARD.sha256').read_text().splitlines())
    require(len(entries) >= len(baseline), 'Missing Go bootstrap inputs; review recipe')
    for name, sha in entries.items():
        require(baseline.get(name, sha) == sha, f'Checksum drift: {name}')
    return ''.join(f'{sha}  {name}\n' for name, sha in entries.items())


def lock():
    refs = json.loads(os.environ['REFS'])
    require(set(refs) == set(REPOS) and all(re.fullmatch(SHA, v) for v in refs.values()), 'Invalid plan')
    require(not WORK.exists() and not WORK.is_symlink(), 'Use a clean workspace')
    WORK.mkdir()
    subprocess.run(['git', 'checkout-index', '--all', '--prefix=work/'], check=True)
    if os.environ['MODE'] == 'stable':
        require(refs == pinned(WORK), 'Unexpected stable revisions')
    else:
        require(os.environ['MODE'] == 'latest', 'Invalid mode')
        (WORK / 'archives').mkdir()
        target = 'x86' if (WORK / 'x86.config').is_file() else 'rockchip'
        files = {REPOS[0]: {f'target/linux/{target}/Makefile': None, 'include/kernel-6.18': None}}
        if target == 'x86':
            files[REPOS[2]] = {'net/adguardhome/Makefile': None, 'lang/golang/golang/Makefile': None}
        lines = [archive(repo, refs[repo], files.get(repo, {})) for repo in REPOS]
        lines.append(kernel_lock(*files[REPOS[0]].values()))
        if target == 'x86':
            (WORK / 'ADGUARD.sha256').write_bytes(adguard_lock(*files[REPOS[2]].values()).encode('ascii'))
        (WORK / 'SOURCES.sha256').write_bytes(('\n'.join(lines) + '\n').encode('ascii'))
    require(pinned(WORK) == refs, 'Commit mismatch')
    summary(f'### {os.environ["MODE"]}: Linux {kernel_version(WORK)}')
    summary('```\n' + (WORK / 'SOURCES.sha256').read_text() + '```')


def stage():
    # Only copy named, verified final files. Never upload the build directory or keys/.
    x86 = (WORK / 'x86.config').is_file()
    out = WORK / ('output' if x86 else 'verified-lean-sysupgrade')
    dest = Path('artifact')
    dest.mkdir()
    if x86:
        images = [f'openwrt-x86-64-generic-{fs}-combined{efi}.img.gz'
                  for fs in ('ext4', 'squashfs') for efi in ('', '-efi')]
        images += ['lean-x86_64-adguard-bios.vmdk', 'lean-x86_64-adguard-uefi.vmdk',
                   'adguardhome-ipks-x86_64.zip']
        records = ['ADGUARD.sha256', 'x86.config']
    else:
        images = ['boot_linux-32MiB.img', 'rootfs.img', 'lean-tb-rk3399prod-16g-sysupgrade.bin']
        records = ['BOARD.sha256', 'lean.config', 'docs/SAFETY.md']
    version = kernel_version(WORK)
    manifest = (out / 'packages.manifest').read_text()
    require(any(s.startswith(f'kernel - {version}-') for s in manifest.splitlines()), 'Kernel mismatch')
    sums = (out / 'SHA256SUMS').read_text().splitlines()
    for p in [out / n for n in images + ['packages.manifest']] + [WORK / n for n in records + ['SOURCES.sha256']]:
        require(p.is_file() and not p.is_symlink() and p.stat().st_size and
                p.resolve().is_relative_to(WORK.resolve()), f'Invalid artifact: {p}')
        shutil.copyfile(p, dest / p.name)
        if p.name in images:
            require(f'{digest(dest / p.name)}  {p.name}' in sums, f'Image changed: {p.name}')
    meta = {key: os.environ[key] for key in ('GITHUB_REPOSITORY', 'GITHUB_SHA', 'GITHUB_RUN_ID',
                                             'GITHUB_RUN_ATTEMPT', 'MODE')}
    meta.update(kernel=version, sources=pinned(WORK), testing='offline only; temporary signing keys')
    if not x86:
        meta['board_commit'] = single(r"^REVISION = '([a-f0-9]{40})'$", (WORK / 'scripts/board.py').read_text())
    (dest / 'build.json').write_text(json.dumps(meta, indent=2) + '\n')
    sums = ''.join(f'{digest(p)}  {p.name}\n' for p in sorted(dest.iterdir()))
    (dest / 'SHA256SUMS').write_bytes(sums.encode('ascii'))
    subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=dest, check=True)
    summary('### Offline checks only — temporary keys, not a release\n```\n' + sums + '```')


if __name__ == '__main__':
    {'plan': plan, 'lock': lock, 'stage': stage,
     'kernel': lambda: print(kernel_version(Path.cwd())),
     'revision': lambda: print('git-' + pinned(Path.cwd())[REPOS[0]][:12])}[sys.argv[1]]()
