"""One bounded, credential-free HTTPS check of publicly listed proxy endpoints."""
import concurrent.futures
import csv
import datetime
import html
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import requests

sys.stdout.reconfigure(encoding='utf-8')
root = Path(__file__).resolve().parents[1]
output = root/'proxy-research-20261125'
output.mkdir(exist_ok=True)
sources = ['https://geonode.com/free-proxy-list/india',
           'https://publicvpnlist.com/proxies/country/in/',
           'https://proxycompass.com/free-proxies/asia/india/',
           'https://databay.com/free-proxy-list/india',
           'https://proxylister.com/free-proxies/country/india',
           'https://proxysale.biz/freeproxy/in',
           'https://justfreeproxies.com/free-proxy-list/in',
           'https://proxmint.com/free-proxies/india',
           'https://mobihub.biz/en/freeproxy/in',
           'https://stormsia.github.io/proxy-list/country/in/',
           'https://proxyo2.com/countries/IN',
           'https://proxydb.net/?country=IN',
           'https://proxycheck.app/free-proxies/in/socks4',
           'https://maximilianfeix.github.io/proxy-scraper/country/in/',
           'https://onlinecybertools.com/proxies/country/india',
           'https://thefreeproxylist.com/india/socks4']
candidates = {}
for source in sources:
    try:
        response = requests.get(source,timeout=15)
        response.raise_for_status()
        for row in re.findall(r'<tr\b[^>]*>.*?</tr>',response.text,re.S):
            row = re.sub(r'<div\b[^>]*style=[\'"][^\'"]*display\s*:\s*none[^\'"]*[\'"][^>]*>.*?</div>', '', row, flags=re.S|re.I)
            cells = [re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]+>',' ',cell))).strip()
                     for cell in re.findall(r'<td\b[^>]*>(.*?)</td>',row,re.S)]
            text = ' '.join(cells)
            match = re.search(r'((?:\d{1,3}\.){3}\d{1,3})(?:\s*:\s*|\s+)(\d{1,5})\b',text)
            protocol = re.search(r'\b(socks5|socks4|https|http)\b',text,re.I)
            if not match or not protocol: continue
            if not ipaddress.ip_address(match[1]).is_global: continue
            # These lists label HTTP CONNECT capability as HTTPS. The connection
            # to the proxy itself is HTTP unless its published URL says https://.
            scheme = 'socks5h' if protocol[1].lower()=='socks5' else ('socks4' if protocol[1].lower()=='socks4' else ('https' if f'https://{match[1]}:' in text else 'http'))
            endpoint = f'{scheme}://{match[1]}:{match[2]}'
            location = next((c for c in cells if 'India' in c), 'India (listed; city unspecified)')
            candidates.setdefault(endpoint,dict(endpoint=endpoint,source=source,listed_location=location))
    except Exception as error:
        print('Listing fetch failed:',source,type(error).__name__,flush=True)

for source in ['https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/main/proxies/countries/in/data.csv',
               'https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/IN/data.json']:
    try:
        response=requests.get(source,timeout=20);response.raise_for_status()
        records=list(csv.DictReader(response.text.splitlines())) if source.endswith('.csv') else response.json()
        for entry in records:
            protocol=entry['protocol'].lower()
            if protocol not in ('http','https','socks5','socks4'):continue
            if not ipaddress.ip_address(entry['ip']).is_global:continue
            scheme='socks5h' if protocol=='socks5' else protocol
            endpoint=f"{scheme}://{entry['ip']}:{entry['port']}"
            location=entry.get('city') or entry.get('geolocation',{}).get('city') or 'India (listed)'
            candidates.setdefault(endpoint,dict(endpoint=endpoint,source=source,listed_location=location))
    except Exception as error:print('Feed fetch failed:',source,type(error).__name__,flush=True)
# Additional public country feeds, downloaded as data only.
def add_endpoint(endpoint, source, location='India (listed)'):
    endpoint=endpoint.replace('socks5://','socks5h://')
    if not re.fullmatch(r'(?:http|https|socks5h|socks4)://[0-9.]+:[0-9]+',endpoint):return
    if not ipaddress.ip_address(endpoint.split('://')[1].split(':')[0]).is_global:return
    candidates.setdefault(endpoint,dict(endpoint=endpoint,source=source,listed_location=location))

if (output/'fusion.data').exists():
    for endpoint in (output/'fusion.data').read_text().splitlines():
        add_endpoint(endpoint,'https://github.com/FusionProxies/free-proxy-list')
if (output/'geonode-api.json').exists():
    for entry in json.loads((output/'geonode-api.json').read_text(encoding='utf-8')).get('data',[]):
        if entry.get('country')!='IN':continue
        for protocol in entry.get('protocols',[]):
            if protocol not in ('http','https','socks5','socks4'):continue
            add_endpoint(f"{protocol if protocol.startswith('socks') else 'http'}://{entry['ip']}:{entry['port']}",'https://geonode.com/free-proxy-list/india',entry.get('city','India (listed)'))
if (output/'monosans.data').exists():
    for entry in json.loads((output/'monosans.data').read_text(encoding='utf-8')):
        if entry.get('geolocation',{}).get('country',{}).get('iso_code')!='IN':continue
        if entry.get('username') or entry.get('password'):continue
        city=entry.get('geolocation',{}).get('city',{}).get('names',{}).get('en','India (listed)')
        add_endpoint(f"{entry['protocol']}://{entry['host']}:{entry['port']}",'https://github.com/monosans/proxy-list',city)
if (output/'dahono.data').exists():
    country=set((output/'dahono.data').read_text().splitlines())
    for protocol in ('http','https','socks5','socks4'):
        path=output/f'dahono-{protocol}.txt'
        if not path.exists():continue
        for endpoint in path.read_text().splitlines():
            address=endpoint.split('://')[-1]
            if address in country:
                add_endpoint((protocol if protocol.startswith('socks') else 'http')+'://'+address,'https://github.com/Dahono-com/free-proxy-list')
(output/'expanded-candidates.json').write_text(json.dumps(list(candidates.values()),indent=2))

# Additional northern candidates explicitly listed in web search results.
for endpoint,location,source in [
    ('socks5h://34.131.151.65:1080','Delhi, India','https://proxycheck.app/free-proxies/in'),
    ('http://103.47.238.157:55243','Mohali, Punjab, India','https://iproyal.com/proxies-by-location/asia/india/?page=103'),
    ('http://115.241.229.18:8020','Himachal Pradesh, India','https://hproxy.com/free-proxy-list/115.241.229.18-8020'),
    ('http://115.241.225.42:80','Himachal Pradesh, India','https://thefreeproxylist.com/115.241.225.42-80'),
    ('http://103.178.176.14:8080','Talwandi Bhai, Punjab, India','https://getfreeproxy.com/tools/proxy-protocol-parser?id=sba7m5')]:
    candidates.setdefault(endpoint,dict(endpoint=endpoint,source=source,listed_location=location))

def check(candidate):
    started=time.monotonic()
    run=subprocess.run(['curl.exe','--silent','--show-error','--connect-timeout','6','--max-time','12',
        '--max-filesize','32000','--noproxy','','--proxy',candidate['endpoint'],'https://ipwho.is/'],
        capture_output=True,text=True,timeout=15)
    row=dict(candidate,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
             elapsed_ms=round((time.monotonic()-started)*1000),curl_code=run.returncode,status='FAILED')
    if run.returncode:
        row['error']=run.stderr.strip()[:300]
    else:
        try:
            data=json.loads(run.stdout)
            row.update(exit_ip=data.get('ip'),country=data.get('country_code'),region=data.get('region'),city=data.get('city'))
            if data.get('success') and ipaddress.ip_address(data.get('ip','')).is_global and data.get('country_code')=='IN':
                row['status']='VERIFIED_INDIA_HTTPS'
                repeat=subprocess.run(['curl.exe','--silent','--show-error','--connect-timeout','6','--max-time','12',
                    '--max-filesize','32000','--noproxy','','--proxy',candidate['endpoint'],'https://api.ipify.org?format=json'],
                    capture_output=True,text=True,timeout=15)
                try: row['independent_https_recheck']=repeat.returncode==0 and json.loads(repeat.stdout).get('ip')==row['exit_ip']
                except ValueError: row['independent_https_recheck']=False
                if not row['independent_https_recheck']:row['status']='RECHECK_FAILED'
            else: row['status']='EXIT_NOT_VERIFIED_INDIA'
        except (ValueError,TypeError): row['error']='Invalid IP verification response'
    return row

rows=json.loads((output/'results.json').read_text())['results'] if (output/'results.json').exists() else []
seen={row['endpoint'] for row in rows}
fresh=[c for c in candidates.values() if c['endpoint'] not in seen]
fresh.sort(key=lambda c:(not c['endpoint'].startswith('socks'),not any(place in c['listed_location'].lower() for place in ('delhi','haryana','punjab','chandigarh','himachal')),c['endpoint']))
print('Testing',len(fresh),'new published HTTP/SOCKS candidates; twelve at a time.',flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
    for row in executor.map(check,fresh):
        rows.append(row)
        if row['status']=='VERIFIED_INDIA_HTTPS' or len(rows)%10==0:
            print('TESTED',len(rows),row['status'],row['endpoint'],row.get('region',''),flush=True)
        (output/'results.json').write_text(json.dumps(dict(total_tested=len(rows),results=rows),indent=2))
report=dict(checked_date='2026-11-25',method='HTTPS request to ipwho.is via curl; TLS validation enabled; no credentials; no app configuration changes',
            total_tested=len(rows),passed=sum(r['status']=='VERIFIED_INDIA_HTTPS' and r.get('independent_https_recheck') for r in rows),results=rows)
(output/'results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print('TOTAL',report['total_tested'],'PASSED',report['passed'],flush=True)
