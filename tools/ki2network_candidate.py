#!/usr/bin/env python3
"""Build unpublished network candidates from stage3 and the signed v1.3.0 ISOs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone

import ki2build
import ki2installcatalog
import ki2integrity
import ki2media
import ki2provenance
import ki2repo


BASELINE_SHA = {
    'gnome': '6ac7f75c3cc26b6023ef3bc562fd5018857f106cf0ded5a0ce0574150943cb2a',
    'minimal': '702d60800c046b806d85c30531aa7ec810f952c2f02804bc534f04b468dc4f77',
}
STABLE_KEY_SHA = 'beb6bda5da0ba168ac2c2c46bed09d0a959583a324c8a8b8f7412df3842e0e9d'
GNOME_RECIPES = ('libnl', 'wpa-supplicant', 'wireless-regdb', 'firmware-intel-ax200', 'linux', 'kiki-gnome-desktop')


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def lock_source(repo, work):
    commit = subprocess.check_output(['git', '-C', repo, 'rev-parse', 'HEAD'], text=True).strip()
    archive = work / 'source-inputs.tar'
    root = work / 'source'
    root.mkdir()
    run('git', '-C', repo, 'archive', '--format=tar', '-o', archive, commit)
    run('tar', '-xf', archive, '-C', root)
    files = {file.relative_to(root).as_posix(): ki2provenance.sha(file)
             for file in sorted(root.rglob('*')) if file.is_file()}
    # The input receipt format accepts only regular file records.
    with tarfile.open(archive, 'w') as stream:
        for name in files:
            stream.add(root / name, arcname=name, recursive=False)
    receipt = work / 'build-inputs.json'
    ki2repo.write_json(receipt, {
        'schema': 'kiki-build-inputs-v1', 'source_state': 'clean', 'source_commit': commit,
        'source_archive': archive.name, 'source_archive_sha256': ki2provenance.sha(archive),
        'source_tree_sha256': hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
        'files': files,
    })
    ki2provenance.load_build_inputs(root, receipt)
    return root, receipt, commit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('variant', choices=BASELINE_SHA)
    parser.add_argument('--baseline-iso', type=Path, required=True)
    parser.add_argument('--baseline-key', type=Path, required=True)
    parser.add_argument('--work-dir', type=Path, required=True, help='new private candidate directory')
    parser.add_argument('--source-cache', type=Path, required=True, help='pinned upstream downloads')
    parser.add_argument('--toolchain-id', required=True)
    parser.add_argument('--jobs', type=int, default=2)
    args = parser.parse_args()
    grade = args.variant
    repo = Path(__file__).resolve().parents[1]
    if ki2provenance.sha(args.baseline_iso) != BASELINE_SHA[grade] or ki2provenance.sha(args.baseline_key) != STABLE_KEY_SHA:
        parser.error('the v1.3.0 baseline ISO or trust key differs from the release pins')
    work = args.work_dir.resolve()
    work.mkdir(mode=0o700)
    tmp = work / 'tmp'
    tmp.mkdir()
    os.environ.update(TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE='1')
    tempfile.tempdir = str(tmp)
    extracted = work / 'baseline'
    extracted.mkdir()
    run('xorriso', '-osirrox', 'on', '-indev', args.baseline_iso, '-extract', '/kiki', extracted / 'kiki')
    ki2media.verify_media(extracted, args.baseline_key)
    source, receipt, commit = lock_source(repo, work)
    print('Building source commit', commit, flush=True)
    profile = 'desktop-gnome' if grade == 'gnome' else 'minimal-systemd'
    catalog = ki2installcatalog.load(source / ki2installcatalog.CATALOG.relative_to(repo))
    selected = next(item['groups'] for item in catalog['profiles'] if item['id'] == profile)
    expanded = ki2installcatalog.expand(catalog, selected)

    baseline = extracted / 'kiki'
    index = ki2media.read_json_bytes((baseline / 'repo/index.x86_64.json').read_bytes())
    records = {entry['name']: entry for entry in index['packages']}
    packed = work / 'packages/x86_64'
    packed.mkdir(parents=True)
    repository = work / 'repo'
    repository.mkdir()
    recipes = ki2build.load_recipes(source / 'distro/recipes')
    targets = ['kiki-netconfig']
    if grade == 'gnome':
        targets += GNOME_RECIPES
        recipes.update(ki2build.load_recipes(source / 'distro/recipe-variants/v13-gnome'))
    ctx = ki2build.BuildContext(repo_root=source, recipe_dir=source / 'distro/recipes', arch='x86_64',
        source_cache=args.source_cache.resolve(), build_dir=work / 'build', packages_dir=packed.parent,
        repo_dir=repository, rootfs_dir=work / 'rootfs', jobs=args.jobs, toolchain_id=args.toolchain_id,
        dry_run=False, clean_rootfs=False, allow_unpinned=False, verbose=False)
    state = {}
    for name, entry in records.items():
        archive = packed / entry['file']
        os.link(baseline / 'packages/x86_64' / entry['file'], archive)
        manifest = ki2build.read_package_manifest(archive)
        state[name] = ki2build.BuildRecord(manifest['build_key'], str(archive), '', 'signed-baseline', {})
        if name not in targets:
            manifest.update(architectures=['x86_64'], source={'type': 'local', 'path': str(archive)},
                            build={'system': 'prebuilt'}, dependencies={'build': [], 'runtime': entry['runtime_dependencies']})
            recipes[name] = ki2build.normalize_recipe(manifest, archive)
    ki2build.save_state(ctx, state)
    ki2build.build_recipes(ctx, recipes, targets)
    for name in targets:
        archive = ki2build.package_path(ctx, recipes[name])
        audit = ki2integrity.audit_payload(archive)
        if audit['errors']:
            raise ValueError(f'{name}: {audit["errors"]}')
        previous = records.get(name)
        if previous and previous['file'] != archive.name:
            (packed / previous['file']).unlink()
        records[name] = ki2repo.package_entry(archive, ki2build.read_package_manifest(archive))
    index['packages'] = sorted(records.values(), key=lambda entry: entry['name'])
    ki2repo.write_json(repository / 'index.x86_64.json', index)
    empty_isos = work / 'no-published-isos'
    empty_isos.mkdir()
    public_key = work / 'candidate.ed25519.pub'
    channel = 'v13-network-' + grade + '-candidate'
    with tempfile.TemporaryDirectory(prefix='candidate-key-', dir=tmp) as keydir:
        key = Path(keydir) / 'candidate.key'
        run('openssl', 'genpkey', '-algorithm', 'Ed25519', '-out', key)
        run('openssl', 'pkey', '-in', key, '-pubout', '-out', public_key)
        metadata = ki2repo.build_metadata(name=channel, title='KIKI OS network candidate',
            description='Private rebuild for verification', channel=channel, arch='x86_64', base_url='',
            created_at=datetime.now(timezone.utc).isoformat(), repo_dir=repository, packages_dir=packed,
            iso_dir=empty_isos, packages=index['packages'])
        ki2repo.write_json(repository / 'metadata.x86_64.json', ki2repo.sign_metadata_ed25519(metadata, key))

    ordered = ki2media.runtime_closure(index, expanded['packages'])
    ki2build.assemble_rootfs(ctx, recipes, ordered, {'boot': {
        'default_target': expanded['default_target']}})
    iso = work / f'kiki-os-1.3.0-{grade}-network-stage3-candidate.iso'
    run(sys.executable, source / 'tools/ki2bootiso.py', '--repo-root', source, '--profile', profile,
        '--mode', 'installer', '--no-install-image', '--rootfs-dir', ctx.rootfs_dir, '--repo-dir', repository,
        '--packages-dir', packed, '--kernel', ctx.rootfs_dir / 'boot/vmlinuz-kiki', '--media-public-key', public_key,
        '--build-inputs', receipt, '--output', iso)
    readback = work / 'readback'
    readback.mkdir()
    run('xorriso', '-osirrox', 'on', '-indev', iso, '-extract', '/kiki', readback / 'kiki')
    packages = ki2media.verify_media(readback, public_key)
    if (readback / 'kiki/build-inputs.json').read_bytes() != receipt.read_bytes():
        raise ValueError('candidate ISO source receipt differs from the build input')
    digest = ki2provenance.sha(iso)
    ki2repo.write_json(work / 'verification.json', {'source_commit': commit, 'iso_sha256': digest,
        'baseline_iso_sha256': BASELINE_SHA[grade], 'package_count': packages, 'rebuilt': targets, 'channel': channel})
    print(f'Verified {packages} signed packages in {iso} ({digest})', flush=True)


if __name__ == '__main__':
    main()
