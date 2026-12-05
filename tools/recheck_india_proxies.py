"""Recheck previously responding public proxies without changing bot settings."""
import concurrent.futures
import datetime
import ipaddress
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'proxy-research-20261125'

def fetch(endpoint, url):
    started = time.monotonic()
    try:
        result = subprocess.run(
            ['curl.exe', '--silent', '--show-error', '--connect-timeout', '10',
             '--max-time', '20', '--max-filesize', '32000', '--noproxy', '',
             '--proxy', endpoint, url], capture_output=True, text=True, timeout=23)
        record = {'url': url, 'code': result.returncode,
                  'elapsed_ms': round((time.monotonic()-started)*1000)}
        if result.returncode:
            record['error'] = result.stderr.strip()[:300]
        else:
            try:
                record['response'] = json.loads(result.stdout)
            except ValueError:
                record['error'] = 'Not a JSON response'
        return record
    except subprocess.TimeoutExpired:
        return {'url': url, 'error': 'Subprocess timed out'}

def check(candidate):
    row = {key: candidate[key] for key in ('endpoint', 'source', 'listed_location') if key in candidate}
    row['attempts'] = []
    row['verified'] = False
    for attempt in range(2):
        geo = fetch(row['endpoint'], 'https://ipwho.is/')
        echo = fetch(row['endpoint'], 'https://api.ipify.org?format=json')
        row['attempts'].append({'geolocation': geo, 'independent_echo': echo})
        data = geo.get('response', {})
        exit_ip = data.get('ip')
        echo_ip = echo.get('response', {}).get('ip')
        echo_location = data
        if echo_ip and echo_ip != exit_ip:
            try:
                if ipaddress.ip_address(echo_ip).is_global:
                    lookup = fetch('', 'https://ipwho.is/'+echo_ip)
                    row['attempts'][-1]['second_exit_location'] = lookup
                    echo_location = lookup.get('response', {})
            except ValueError:
                echo_location = {}
        if data.get('success') and data.get('country_code') == 'IN' and echo_ip and echo_location.get('success') and echo_location.get('country_code') == 'IN':
            if ipaddress.ip_address(exit_ip).is_global and ipaddress.ip_address(echo_ip).is_global:
                row.update(verified=True, exit_ip=echo_ip, geolocation_exit_ip=exit_ip, city=echo_location.get('city'),
                           region=echo_location.get('region'), country='IN',
                           elapsed_ms=geo['elapsed_ms'], needed_retry=attempt>0)
                break
    row['checked_at_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    print(row['endpoint'], 'PASS' if row['verified'] else 'FAIL', row.get('city', ''), flush=True)
    return row

if __name__ == '__main__':
    previous = json.loads((OUTPUT/'results.json').read_text(encoding='utf-8'))['results']
    candidates = {row['endpoint']: row for row in previous if row.get('country') == 'IN'}
    print('Rechecking', len(candidates), 'previously responding Indian candidates.', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        rows = list(executor.map(check, candidates.values()))
    report = {'checked_date': '2026-11-25', 'method': 'Two HTTPS endpoints, both exit IPs located in India, TLS validation enabled; at most two attempts. Different IPv4/IPv6 exits are independently geolocated.', 'results': rows}
    (OUTPUT/'rechecked.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    unique = {}
    for row in rows:
        if row['verified']:
            unique.setdefault(row['exit_ip'], row)
    verified = sorted(unique.values(), key=lambda row: (row['region'] not in ('Haryana','Punjab','Himachal Pradesh','Chandigarh','Delhi'),row['region'],row['city']))
    (OUTPUT/'verified-india-proxies.txt').write_text('\n'.join(row['endpoint'].replace('socks5h://','socks5://') for row in verified)+'\n', encoding='utf-8')
    print('VERIFIED DISTINCT INDIA EXIT IPS:', len(verified), flush=True)
