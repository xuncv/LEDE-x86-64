#!/usr/bin/env python3
"""Check the expanded seed and inspect signed x86 images without mounting them."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
from ci import kernel_version, single
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LEDE = ROOT / 'lede'
BIN = LEDE / 'bin/targets/x86/64'
TOOLS = LEDE / 'staging_dir/host/bin'
REQUIRED = ('opkg', 'adguardhome', 'luci-app-adguardhome', 'luci-app-ssr-plus',
            'shadowsocksr-libev-ssr-local', 'shadowsocksr-libev-ssr-redir',
            'luci-app-sqm', 'wireguard-tools', 'luci-app-ddns', 'luci-app-nlbwmon',
            'kmod-vmxnet3', 'luci-i18n-base-zh-cn')


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def check_config():
    expanded = set((LEDE / '.config').read_text().splitlines())
    seed = set((ROOT / 'x86.config').read_text().splitlines())
    required = {'CONFIG_TARGET_x86_64_DEVICE_generic=y', 'CONFIG_LINUX_6_18=y',
                'CONFIG_TARGET_ROOTFS_SQUASHFS=y', 'CONFIG_TARGET_ROOTFS_EXT4FS=y',
                'CONFIG_GRUB_IMAGES=y', 'CONFIG_GRUB_EFI_IMAGES=y', 'CONFIG_TARGET_IMAGES_GZIP=y',
                'CONFIG_TARGET_KERNEL_PARTSIZE=64', 'CONFIG_TARGET_ROOTFS_PARTSIZE=512'}
    required.update(f'CONFIG_PACKAGE_{pkg}=y' for pkg in REQUIRED)
    missing = (seed | required) - expanded
    require(not missing, f'Unexpected config; missing {sorted(missing)}')
    require('CONFIG_USE_APK=y' not in expanded, 'This profile requires OPKG/IPK, not APK')
    print('x86 config, signed OPKG/IPK and required packages OK')


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def inspect_disk(raw, fs, efi):
    table = json.loads(sp.check_output(['sfdisk', '--json', raw]))['partitiontable']
    require(table['label'] == ('gpt' if efi else 'dos'), 'Unexpected partition table')
    sector = table.get('sectorsize', 512)
    parts = {p['node']: p['start'] * sector for p in table['partitions']}
    root = parts[str(raw) + '2']
    with raw.open('rb') as f:
        f.seek(root if fs == 'squashfs' else root + 1080)
        magic = b'hsqs' if fs == 'squashfs' else b'\x53\xef'
        require(f.read(len(magic)) == magic, 'Invalid root filesystem')
    if efi:
        boot = parts[str(raw) + '1']
        loader = raw.with_name('loader.efi')
        sp.run([TOOLS / 'mcopy', '-i', f'{raw}@@{boot}', '::/EFI/BOOT/BOOTX64.EFI', loader], check=True)
        require(loader.read_bytes().startswith(b'MZ'), 'Invalid EFI loader')
    if fs == 'squashfs':
        paths = sp.check_output(['unsquashfs', '-o', str(root), '-ls', raw], text=True).splitlines()
        for rel in ('usr/bin/AdGuardHome', 'usr/bin/ssr-local', 'usr/bin/ssr-redir',
                    'etc/init.d/adguardhome', 'www/luci-static/resources/view/adguardhome/config.js'):
            require(any(p.endswith('/' + rel) for p in paths), f'Missing {rel}')


def export_image(out, fs, efi):
    suffix = '-efi' if efi else ''
    image = BIN / f'openwrt-x86-64-generic-{fs}-combined{suffix}.img.gz'
    with TemporaryDirectory(dir=ROOT) as tmp:
        sig, member, raw = (Path(tmp) / x for x in ('image.ucert', 'disk.gz', 'disk.img'))
        with member.open('xb') as dst:
            sp.run([TOOLS / 'fwtool', '-T', '-s', sig, image], stdout=dst, check=True)
        env = dict(os.environ, PATH=f"{TOOLS}:{os.environ['PATH']}")
        sp.run([TOOLS / 'ucert', '-V', '-m', member, '-c', sig, '-p', LEDE / 'key-build.pub'],
               env=env, check=True)
        with gzip.open(member, 'rb') as src, raw.open('xb') as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        inspect_disk(raw, fs, efi)
        if fs == 'squashfs':
            mode = 'uefi' if efi else 'bios'
            disk = out / f'lean-x86_64-adguard-{mode}.vmdk'
            sp.run(['qemu-img', 'convert', '-f', 'raw', '-O', 'vmdk', '-o',
                    'subformat=streamOptimized,adapter_type=lsilogic', raw, disk], check=True)
            sp.run(['qemu-img', 'compare', '-f', 'raw', '-F', 'vmdk', raw, disk], check=True)
            info = json.loads(sp.check_output(['qemu-img', 'info', '--output=json', disk]))
            require(info['virtual-size'] == raw.stat().st_size and
                    info['format-specific']['data']['create-type'] == 'streamOptimized', 'VMDK mismatch')
    shutil.copyfile(image, out / image.name)


def export_packages(out):
    with zipfile.ZipFile(out / 'adguardhome-ipks-x86_64.zip', 'x') as z:
        sums = []
        for name in ('adguardhome', 'luci-app-adguardhome'):
            pkg, = (LEDE / 'bin/packages').rglob(name + '_*.ipk')
            z.write(pkg, arcname=pkg.name)
            sums.append(f'{digest(pkg)}  {pkg.name}\n')
        z.writestr('SHA256SUMS.txt', ''.join(sums))


def images():
    target = ROOT / 'output'
    require(not target.exists() and not target.is_symlink(), 'Refusing to overwrite output')
    sp.run(['sha256sum', '-c', 'sha256sums'], cwd=BIN, check=True)
    manifest = BIN / 'openwrt-x86-64-generic.manifest'
    packages = dict(line.split(' - ', 1) for line in manifest.read_text().splitlines() if ' - ' in line)
    for name in REQUIRED:
        require(name in packages, f'Manifest missing {name}')
    agh = single(r'^[a-f0-9]{64}  adguardhome-([0-9.]+)\.tar\.gz$', (ROOT / 'ADGUARD.sha256').read_text())
    release = single(r'^PKG_RELEASE:=(\d+)$', (ROOT / 'feed-src/packages/net/adguardhome/Makefile').read_text())
    require(packages['kernel'].startswith(kernel_version(ROOT) + '-') and packages['adguardhome'] == f'{agh}-{release}',
            'Kernel or AdGuard Home version mismatch')
    with TemporaryDirectory(dir=ROOT) as tmp:
        out = Path(tmp) / 'verified'
        out.mkdir()
        for fs in ('squashfs', 'ext4'):
            for efi in (False, True):
                export_image(out, fs, efi)
        export_packages(out)
        shutil.copyfile(manifest, out / 'packages.manifest')
        sums = ''.join(f'{digest(p)}  {p.name}\n' for p in sorted(out.iterdir()))
        (out / 'SHA256SUMS').write_text(sums)
        sp.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=out, check=True)
        out.rename(target)
    print('Offline checks passed; boot and network behavior not tested.')


if __name__ == '__main__':
    require(sys.argv[1:] in (['config'], ['images']), 'Expected config or images')
    check_config()
    if sys.argv[1] == 'images':
        require(os.geteuid() != 0, 'Do not build as root')
        images()
