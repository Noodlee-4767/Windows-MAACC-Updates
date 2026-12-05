"""Alternate versions sequentially; never run the two workloads simultaneously."""
import json
from pathlib import Path
import statistics
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
results = {'1.2.6': [], '1.2.7': []}
for run in range(1, 4):
    for version in (('1.2.6', '1.2.7') if run % 2 else ('1.2.7', '1.2.6')):
        print(f'Measuring {version}, repeat {run}/3', flush=True)
        completed = subprocess.run([sys.executable, str(root/'tools/measure_performance.py'), version, str(run)], capture_output=True, text=True)
        if completed.returncode:
            print(completed.stdout);print(completed.stderr);raise SystemExit(completed.returncode)
        results[version].append(json.loads((root/f'test-output/performance-{version}-{run}.json').read_text()))
summary = {'environment': {key:results['1.2.7'][0][key] for key in ('platform','cpu','ram_gib','python','browser','caveat')}, 'repeats':3, 'medians':{}}
for version, runs in results.items():
    summary['medians'][version] = {phase:{metric:round(statistics.median(row[phase][metric] for row in runs),3)
        for metric in runs[0][phase]} for phase in ('idle_gui','six_tabs_idle','active')}
summary['runs'] = results
(root/'test-output/performance-comparison.json').write_text(json.dumps(summary,indent=2))
print(json.dumps({k:v for k,v in summary.items() if k != 'runs'},indent=2))
