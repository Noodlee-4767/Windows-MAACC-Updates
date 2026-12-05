"""Publish verified local assets to Releases using Git Credential Manager."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REPO = 'Noodlee-4767/Windows-MAACC-Updates'
API = 'https://api.github.com/repos/' + REPO


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory():
    releases = {}
    candidates = [*ROOT.glob('*.msupdate'), *ROOT.glob('*.exe'),
                  *ROOT.joinpath('release').glob('*.msupdate'),
                  *ROOT.joinpath('release').glob('*.zip'),
                  *ROOT.joinpath('release').glob('*.exe')]
    for path in candidates:
        match = re.search(r'v(\d+\.\d+\.\d+)', path.name)
        if not match:
            raise ValueError('Cannot infer release version for ' + path.name)
        assets = releases.setdefault('v' + match[1], {})
        if path.name in assets and digest(path) != digest(assets[path.name]):
            raise ValueError('Conflicting local asset bytes: ' + path.name)
        assets[path.name] = path
    feed = json.loads((ROOT/'Windows-latest.json').read_text(encoding='utf-8'))
    latest = 'v' + feed['version']
    current = releases[latest]
    package_name = urllib.parse.unquote(feed['package_url'].rsplit('/', 1)[1])
    package = current[package_name]
    expected_url = f'https://github.com/{REPO}/releases/download/{latest}/{package_name}'
    if feed['package_url'] != expected_url or digest(package) != feed['sha256'] or package.stat().st_size != feed['size']:
        raise ValueError('Updater feed does not match the planned release asset')
    for path in (ROOT/'release').iterdir():
        if path.is_file() and path.suffix in ('.json', '.txt', '.py') and path.name != 'performance-comparison.json':
            current[path.name] = path
    if (ROOT/'Windows-latest.json').read_bytes() != current['Windows-latest.json'].read_bytes():
        raise ValueError('Root and release updater feeds differ')
    return releases, latest


class GitHub:
    def __init__(self):
        result = subprocess.run(['git', '-c', 'credential.interactive=never', 'credential', 'fill'],
                                input='protocol=https\nhost=github.com\n\n', text=True,
                                capture_output=True, timeout=20,
                                env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never'))
        fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        self.token = fields.get('password')
        if not self.token:
            raise RuntimeError('Sign in first: git credential-manager github login --device --no-ui')

    def request(self, url, method='GET', data=None, binary=False):
        headers = {'Authorization': 'Bearer ' + self.token, 'Accept': 'application/vnd.github+json',
                   'X-GitHub-Api-Version': '2022-11-28'}
        if data is not None:
            headers['Content-Type'] = 'application/octet-stream' if binary else 'application/json'
            if not binary:
                data = json.dumps(data).encode()
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f'GitHub returned HTTP {error.code} for {method} {urllib.parse.urlsplit(url).path}') from None

    def asset_digest(self, asset):
        value = asset.get('digest') or ''
        if value.startswith('sha256:'):
            return value[7:]
        # Public asset download: never forward the API credential to redirect hosts.
        with urllib.request.urlopen(asset['browser_download_url'], timeout=60) as response:
            return hashlib.sha256(response.read()).hexdigest()


def publish(releases, latest):
    github = GitHub()
    permissions = github.request(API).get('permissions', {})
    if not permissions.get('push'):
        raise RuntimeError('The authenticated account lacks repository write access')
    existing = {}
    page = 1
    while True:
        batch = github.request(API + f'/releases?per_page=100&page={page}')
        existing.update({item['tag_name']: item for item in batch})
        if len(batch) < 100:
            break
        page += 1
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    archive_head = subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=ROOT, text=True).strip()
    for tag in sorted(releases, key=lambda value: tuple(map(int, value[1:].split('.')))):
        release = existing.get(tag)
        if release is None:
            body = ('\n'.join(json.loads((ROOT/'Windows-latest.json').read_text(encoding='utf-8'))['notes'].splitlines())
                    if tag == latest else 'Archived update packages preserved from the repository and local build output.')
            release = github.request(API + '/releases', 'POST', {
                'tag_name': tag, 'target_commitish': head if tag == latest else archive_head,
                'name': 'Mindspark Bot ' + tag, 'body': body, 'draft': True,
                'prerelease': False})
        remote = {asset['name']: asset for asset in github.request(API + f"/releases/{release['id']}/assets?per_page=100")}
        for name, path in sorted(releases[tag].items()):
            expected = digest(path)
            asset = remote.get(name)
            if asset is None:
                url = release['upload_url'].split('{', 1)[0] + '?' + urllib.parse.urlencode({'name': name})
                asset = github.request(url, 'POST', path.read_bytes(), binary=True)
            if asset['size'] != path.stat().st_size or github.asset_digest(asset) != expected:
                raise RuntimeError('Remote asset hash/size conflict: ' + tag + '/' + name)
            print('Verified ' + tag + '/' + name, flush=True)
        github.request(API + f"/releases/{release['id']}", 'PATCH', {
            'draft': False, 'make_latest': 'true' if tag == latest else 'false'})
        print('Published ' + release['html_url'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan', action='store_true')
    mode.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    planned, newest = inventory()
    if args.plan:
        print(json.dumps({'repository': REPO, 'latest': newest,
                          'releases': {tag: sorted(assets) for tag, assets in planned.items()}}, indent=2))
    else:
        publish(planned, newest)
