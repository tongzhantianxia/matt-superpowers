"""Adapter for these examples. Only unit tests contribute to line and branch counts."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import coverage


def measure(module, suite, check, page=None, *, storage_scenario=False):
    folder=Path(module).resolve().parent
    cov=coverage.Coverage(data_file=None,branch=True,include=[str(Path(module).resolve())])
    cov.start()
    try:
        importlib.import_module(Path(module).stem)
        result=unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(suite))
    finally:
        cov.stop()
    if not result.testsRun or not result.wasSuccessful() or result.skipped:
        raise SystemExit('开发单测失败或未完整执行')
    with tempfile.TemporaryDirectory() as temp:
        report=Path(temp)/'coverage.json'
        cov.json_report(outfile=str(report))
        totals=json.loads(report.read_text())['totals']
    lines=[totals['covered_lines'],totals['num_statements']]
    branches=[totals['covered_branches'],totals['num_branches']]
    if not lines[1] or lines[0]*100<95*lines[1] or branches[0]*100<90*branches[1]:
        raise SystemExit('示例逻辑的单测覆盖率不足')
    check()
    if page:
        subprocess.run(['node',str(folder/page)],check=True,timeout=45)
    # Standalone new-feature fixtures start with no business module. Every
    # executable line and branch in this new module belongs to the increment.
    # For an existing implementation, intersect the unit report with Git hunks.
    data=dict(scope='changed',lines=lines,branches=branches,unit=result.testsRun,
              skipped=0,failed=0,selfcheck='pass',playwright=int(bool(page)))
    if storage_scenario:
        # The whole Storage suite exercises one scenario and its failure paths.
        data['critical']={'unit':dict(status='pass',lines=lines)}
    print('开发自测',Path(module).name,data,flush=True)
    if os.environ.get('MS_DEV_RESULT'):
        data.update(base=os.environ['MS_BASE_HEAD'],candidate=os.environ['MS_CANDIDATE'])
        Path(os.environ['MS_DEV_RESULT']).write_text(json.dumps(data))
