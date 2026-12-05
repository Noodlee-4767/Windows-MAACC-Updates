"""Record source changes, copy evidence, and assemble the complete source bundle."""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

root = Path(__file__).resolve().parents[1]
out = root/'release'

def functions(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    result = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result[node.name] = ast.dump(node, include_attributes=False)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    result[node.name+'.'+child.name] = ast.dump(child, include_attributes=False)
    return result

before = functions(root/'baseline/platforms/windows/mindspark_bot.py')
after = functions(out/'mindspark_bot.py')
changes = dict(modified_installed_files=['mindspark_bot.py'], added_installed_files=[],
               removed_installed_files=[], runtime_config='Optional %LOCALAPPDATA%/MindsparkBot/proxy_config.json',
               modified_functions=sorted(k for k in before.keys() & after.keys() if before[k]!=after[k]),
               added_functions=sorted(after.keys()-before.keys()), removed_functions=sorted(before.keys()-after.keys()),
               preserved_baseline_files=['baseline/manifest.json','baseline/platforms/windows/mindspark_bot.py'],
               development_files=[p.relative_to(root).as_posix() for folder in ('src','tools','tests') for p in (root/folder).iterdir() if p.suffix in ('.py','.json')])
(out/'SOURCE_CHANGES.json').write_text(json.dumps(changes,indent=2),encoding='utf-8')
for name in ('INSTALL_AND_PROXY_GUIDE.txt', 'RELEASE_NOTES.txt'):
    shutil.copyfile(root/'docs'/name, out/name)
for path in (root/'docs/validation').iterdir():
    if path.is_file():
        shutil.copyfile(path, out/path.name)
for name in ('browser-integration.json','proxy-groups-integration.json','certificate-integration.json'):
    report = root/'test-output'/name
    if report.exists():
        shutil.copyfile(report,out/name)
regression = root/'test-output/regression-results-20261126.txt'
if regression.exists():
    shutil.copyfile(regression,out/'regression-results.txt')
current_package = json.loads((out/'update-metadata.json').read_text())['filename']
bundle = out/'Mindspark_Bot_v1.2.9_CertificateBypass_Source.zip'
files = [root/'.gitignore',root/'.gitattributes',root/'README.md',root/'Windows-latest.json',root/'requirements.txt',root/'requirements-dev.txt']
for folder in ('baseline','src','tests','tools','docs','release'):
    files += [p for p in (root/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts
              and p.suffix not in ('.pyc','.zip') and p.name != 'SHA256SUMS.txt'
              and (p.suffix != '.msupdate' or p.name == current_package)
              and p.name != 'performance-comparison.json']
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
    for path in sorted(set(files)):
        archive.write(path,path.relative_to(root).as_posix())
artifacts = [p for p in out.iterdir() if p.is_file() and p.name!='SHA256SUMS.txt'
             and (p.suffix not in ('.msupdate','.zip') or p.name in (current_package,bundle.name))
             and p.name != 'performance-comparison.json']
(out/'SHA256SUMS.txt').write_text('\n'.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name for p in sorted(artifacts))+'\n')
print(json.dumps({'source_bundle':str(bundle),'size':bundle.stat().st_size,'changed_functions':len(changes['modified_functions'])},indent=2))
