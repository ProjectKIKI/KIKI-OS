"""Stage the signed KI2 closure for a network installation before disk writes."""
import argparse
import fnmatch
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import urllib.request

import ki2installcatalog
import ki2media
import ki2provenance
from ki2repo import Ki2RepoError


OFFICIAL_REPOSITORY = 'https://repo.kikios.kr/ki2/v1.3/stable/'
OFFICIAL_CHANNEL = 'v13-lts-stable'
OFFICIAL_KEY_SHA256 = '4878c129fce37c1a6059656dd639d2c7887ac29018df5894c3e4688cdd30d61d'
PROFILES = ('minimal-systemd', 'desktop-gnome')
MIB = 1024 * 1024
PACKAGE_FILENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,240}\.ki2')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def download(get, url, destination, limit, expected=None):
    digest = hashlib.sha256()
    size = 0
    with get(url) as response, destination.open('xb') as output:
        while chunk := response.read(min(MIB, limit - size + 1)):
            size += len(chunk)
            if size > limit:
                raise ki2media.MediaError(f'download exceeds its expected size: {destination.name}')
            digest.update(chunk)
            output.write(chunk)
    if expected is not None:
        ki2media.check_digest(digest.hexdigest(), size, expected, destination.name)


def official_get():
    tls = ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), urllib.request.HTTPSHandler(context=tls))
    return lambda url: opener.open(url, timeout=30)


def configure_network(match, mode, address, gateway, dns, script):
    links = []
    for link in sorted(Path('/sys/class/net').iterdir()):
        if (not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', link.name) or link.name.startswith('-') or
                not (link / 'device').exists() or (link / 'wireless').exists() or
                (link / 'type').read_text().strip() != '1'):
            continue
        if any(fnmatch.fnmatchcase(link.name, pattern) for pattern in match.split()):
            links.append(link.name)
    matches = [name for name in links if name == match]
    candidates = matches or links
    if len(candidates) != 1:
        raise ki2media.MediaError('select one wired interface by name for online installation')
    link = candidates[0]
    if mode == 'static':
        if '/' not in address or not gateway or not dns.split():
            raise ki2media.MediaError('online static IPv4 requires an address/prefix, gateway and DNS')
        address = str(ipaddress.IPv4Interface(address))
        gateway = str(ipaddress.IPv4Address(gateway))
        servers = [str(ipaddress.IPv4Address(value)) for value in dns.split()]
    subprocess.run(['/bin/busybox', 'ip', 'link', 'set', 'dev', link, 'up'], check=True, timeout=10)
    if mode == 'static':
        subprocess.run(['/bin/busybox', 'ip', '-4', 'addr', 'replace', address, 'dev', link], check=True, timeout=10)
        subprocess.run(['/bin/busybox', 'ip', '-4', 'route', 'replace', 'default', 'via', gateway, 'dev', link], check=True, timeout=10)
        Path('/etc/resolv.conf').write_text(''.join(f'nameserver {server}\n' for server in servers))
        return
    subprocess.run(['/bin/busybox', 'udhcpc', '-f', '-n', '-q', '-t', '5', '-T', '3',
                    '-i', link, '-s', str(script)], check=True, timeout=30)


def stage(root, *, get, repository, key, channel, kernel_digest, profile, roots, catalog, capacity):
    if profile not in PROFILES:
        raise ki2media.MediaError('online installation supports Minimal and GNOME')
    selected_profile = next(item for item in catalog['profiles'] if item['id'] == profile)
    required = ki2installcatalog.expand(catalog, selected_profile['groups'])['packages']
    repo = root / 'kiki/repo'
    packages = root / 'kiki/packages/x86_64'
    repo.mkdir(parents=True)
    packages.mkdir(parents=True)
    for filename in ('metadata.x86_64.json', 'index.x86_64.json'):
        download(get, repository + 'repo/' + filename, repo / filename, 8 * MIB)
    index = ki2media.verify_index(root, key)
    origin = ki2provenance.media_origin({}, repo)
    if origin['channel'] != channel:
        raise ki2media.MediaError('signed repository channel differs from the installer channel')
    selected = ki2media.runtime_closure(index, [*required, *roots])
    entries = {item['name']: item for item in index['packages']}
    if 'linux' not in selected or entries['linux']['sha256'] != kernel_digest:
        raise ki2media.MediaError('repository kernel differs from the installer boot media; use matching media')
    seen = set()
    for name in selected:
        entry = entries[name]
        filename = entry.get('file')
        if (not isinstance(filename, str) or not PACKAGE_FILENAME.fullmatch(filename) or filename in seen or
                not isinstance(entry.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', entry['sha256']) or
                type(entry.get('size')) is not int or entry['size'] <= 0):
            raise ki2media.MediaError(f'invalid package descriptor: {name}')
        seen.add(filename)
    total = sum(entries[name]['size'] for name in selected)
    if total > capacity:
        raise ki2media.MediaError('insufficient temporary space to verify the installation packages')
    print(f'Downloading {len(selected)} signed-index packages ({total} bytes).', flush=True)
    for name in selected:
        entry = entries[name]
        download(get, repository + 'packages/x86_64/' + entry['file'], packages / entry['file'],
                 entry['size'], entry)
    return selected, origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--boot-media', type=Path, required=True)
    parser.add_argument('--profile', required=True, choices=PROFILES)
    parser.add_argument('--interface', required=True)
    parser.add_argument('--mode', choices=('dhcp', 'static'), default='dhcp')
    parser.add_argument('--address', default='')
    parser.add_argument('--gateway', default='')
    parser.add_argument('--dns', default='')
    args = parser.parse_args()
    state = Path('/run/kiki')
    cache = state / 'netinstall-media'
    trust = Path('/etc/ki2/trust')
    key = trust / 'netinstall-repo.ed25519.pub'
    try:
        shutil.rmtree(cache, ignore_errors=True)
        cache.mkdir(mode=0o700)
        config = json.loads(Path('/etc/kiki/netinstall.json').read_text())
        boot_index = ki2media.verify_index(args.boot_media, trust / 'installer-repo.ed25519.pub')
        boot_origin = ki2provenance.verified_origin_values(args.boot_media, '/etc/kiki/installer-origin.json')
        kernel_digests = [entry['sha256'] for entry in boot_index['packages'] if entry['name'] == 'linux']
        if len(kernel_digests) != 1 or kernel_digests[0] != config['kernel_sha256']:
            raise ki2media.MediaError('unexpected installer boot kernel package')
        configure_network(args.interface, args.mode, args.address, args.gateway, args.dns,
                          Path(__file__).with_name('ki2netinstall-dhcp.sh'))
        available = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                             if line.startswith('MemAvailable:'))) * 1024
        selected, origin = stage(cache, get=official_get(), repository=OFFICIAL_REPOSITORY,
                                 key=key, channel=OFFICIAL_CHANNEL, kernel_digest=kernel_digests[0],
                                 profile=args.profile, roots=(state / 'selected-packages').read_text().splitlines(),
                                 catalog=ki2installcatalog.load('/etc/kiki/netinstall-groups.json'),
                                 capacity=min(shutil.disk_usage(cache).free, max(0, available - 256 * MIB)))
        for name in ('channel', 'repository_index_sha256', 'metadata_sha256'):
            boot_origin[name] = origin[name]
        (state / 'verified-origin').write_text(''.join(f'{name}={value}\n' for name, value in boot_origin.items()))
        (state / 'resolved-packages').write_text(''.join(name + '\n' for name in selected))
    except (OSError, ValueError, KeyError, http.client.HTTPException, subprocess.SubprocessError, ki2media.MediaError, Ki2RepoError) as error:
        shutil.rmtree(cache, ignore_errors=True)
        print(f'Online repository preparation failed: {error}', file=sys.stderr)
        detail = ' '.join(str(error).split())[:240]
        if isinstance(error, (subprocess.CalledProcessError, subprocess.TimeoutExpired)) and error.cmd[:2] == ['/bin/busybox', 'udhcpc']:
            detail = 'DHCP could not obtain an IP address. Check the network cable or VM switch, then retry.'
        (state / 'netinstall-error').write_text(detail, encoding='utf-8')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
