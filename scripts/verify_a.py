#!/usr/bin/env python3
"""SPEC-M5-VERIFY-A-001：验证已有 A 组候选，保存证据并构建可追溯制品。"""
import argparse
import contextlib
import hashlib
import http.server
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import trace
import unittest
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / 'docs/contributions/member-04/implementation/frontend'


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def validate_output(path):
    """不能把整个仓库、源码目录或既有证据当作输出目录。"""
    if path.exists():
        raise ValueError('输出目录已存在，请使用新的目录')
    for source in [ROOT / 'etl', ROOT / 'scripts', ROOT / 'docs', ROOT / '.git', ROOT / '.github']:
        if path == source or source in path.parents:
            raise ValueError('输出不得位于源码/文档/Git目录内')


def command(out, name, args, expected=0):
    start = time.perf_counter()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8')
    (out / 'logs' / (name + '.stdout.txt')).write_text(result.stdout, encoding='utf-8')
    (out / 'logs' / (name + '.stderr.txt')).write_text(result.stderr, encoding='utf-8')
    record = {'name': name, 'command': list(map(str, args)), 'exit_code': result.returncode,
              'expected_exit_code': expected, 'seconds': round(time.perf_counter()-start, 4)}
    # 失败阶段也先落盘，不能只留下成功记录。
    write_json(out / 'logs' / (name + '.json'), record)
    require(result.returncode == expected, f'{name}退出码{result.returncode}，预期{expected}，见logs')
    return record, result.stdout


def etl_tests(out):
    sys.path.insert(0, str(ROOT))
    tracer = trace.Trace(count=1, trace=0)
    with (out / 'logs/etl-tests.txt').open('w', encoding='utf-8') as log:
        def run_suite():
            suite = unittest.defaultTestLoader.discover(str(ROOT / 'etl/tests'), pattern='test_*.py')
            return unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
        result = tracer.runfunc(run_suite)
    require(result.testsRun >= 15 and result.wasSuccessful(), 'ETL测试未全部通过，见logs/etl-tests.txt')
    counters = tracer.results().counts
    coverage = {}
    # 与标准库trace命令一致，以解释器可执行行而非物理总行数为分母。
    for name in ['sources.py', 'normalize.py', 'pipeline.py']:
        path = ROOT / 'etl' / name
        executable = {line for line in trace._find_executable_linenos(str(path))
                      if isinstance(line, int) and line > 0}
        hits = {line for (filename, line), count in counters.items()
                if Path(filename).resolve() == path.resolve() and count > 0}
        covered = len(executable & hits)
        pct = covered / len(executable) * 100
        coverage[name] = {'executable_lines': len(executable), 'covered_lines': covered,
                          'percent': round(pct, 2), 'missing_lines': sorted(executable-hits)}
    write_json(out / 'coverage.json', {
        'definition': 'Python stdlib trace executable lines; tests only; not branch or whole-system coverage',
        'python': platform.python_version(), 'modules': coverage,
    })
    require(all(v['percent'] >= 80 for v in coverage.values()), '至少一个ETL模块行覆盖率低于80%')
    return {'name': 'etl_tests', 'passed': result.testsRun, 'coverage': coverage}


def cli_smoke(out):
    with tempfile.TemporaryDirectory(prefix='soff-m5-') as folder:
        prefix = [sys.executable, '-B', '-m', 'etl', '--db', str(Path(folder) / 'smoke.sqlite3')]
        records = []

        def run(name, *args, expected=0):
            record, stdout = command(out, name, prefix + list(args), expected)
            records.append(record)
            return json.loads(stdout) if expected == 0 else None

        task = run('cli-create', 'create', 'etl/fixtures/manifest.json', '--batch-size', '3')['id']
        stopped = run('cli-stop', 'run', task, '--stop-after-batches', '1')
        require(stopped['status'] == 'STOPPED', 'CLI未安全停止')
        resumed = run('cli-resume', 'resume', task)
        require(resumed['status'] == 'SUCCEEDED', 'CLI恢复失败')
        report = run('cli-report', 'report', task)
        require(report['published']['simulated_count'] == 6, '基准模拟成果数量不符')
        require(report['published']['real_public_count'] == 0, '夹具不能冒充真实公开成果')
        preview = run('cli-preview', 'preview', 'demo', '--simulated')
        require(len(preview) == 6, '模拟预览数量不符')
        require(run('cli-real-preview', 'preview', 'demo') == [], '真实预览泄漏模拟数据')
        update = run('cli-update-create', 'create', 'etl/fixtures/manifest-update.json')['id']
        updated = run('cli-update-run', 'run', update)
        require(updated['status'] == 'SUCCEEDED', '增量任务失败')
        replay = run('cli-replay-create', 'create', 'etl/fixtures/manifest-update.json', '--key', 'm5-replay')['id']
        repeated = run('cli-replay-run', 'run', replay)
        require(repeated['published']['replay'] and repeated['published']['counts']['NEW'] == 0,
                '重放未保持幂等')
        run('cli-missing-task', 'status', 'no-such-task', expected=2)
        return {'name': 'cli_smoke', 'status': 'passed', 'stopped_checkpoint': stopped['checkpoint'],
                'simulated_count': 6, 'real_public_count': 0, 'commands': records}


def frontend_http():
    # 从HTML及全部模块中收集本地静态引用，校验缺失资源后真实HTTP获取。
    files = {'index.html', 'src/app.js'}
    for path in [FRONTEND / 'index.html', *(FRONTEND / 'src').glob('*.js')]:
        content = path.read_text(encoding='utf-8')
        refs = re.findall(r'(?:src|href)=[\"\']([^\"\']+)[\"\']', content) if path.suffix == '.html' else re.findall(r'from\s+[\"\']([^\"\']+)[\"\']', content)
        for ref in refs:
            if ref.startswith(('#', 'http:', 'https:', 'data:')):
                continue
            resolved = (path.parent / ref.split('?')[0]).resolve()
            require(resolved.is_relative_to(FRONTEND), '前端引用越出发布目录')
            require(resolved.is_file(), f'缺少静态资源：{ref}')
            files.add(resolved.relative_to(FRONTEND).as_posix())
    require('模拟' in (FRONTEND / 'src/app.js').read_text(encoding='utf-8'), '前端渲染模块缺少模拟提示')

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(FRONTEND), **kwargs)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in sorted(files):
            with urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/{path}', timeout=5) as response:
                require(response.status == 200, f'HTTP读取失败：{path}')
                require(response.read() == (FRONTEND / path).read_bytes(), f'HTTP内容不一致：{path}')
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    return {'name': 'frontend_http', 'resources': sorted(files), 'status': 'passed',
            'scope': 'Static HTTP and resource existence only; browser interaction is separate'}


def package(out):
    files = [*sorted((ROOT / 'etl').rglob('*.py')), *sorted((ROOT / 'etl').glob('*.sql')),
             ROOT / 'etl/README.md', ROOT / 'etl/development-a.env.example', *sorted((ROOT / 'etl/fixtures').glob('*')),
             *sorted(p for p in FRONTEND.rglob('*') if p.is_file() and 'test' not in p.relative_to(FRONTEND).parts)]
    files = [p for p in files if '__pycache__' not in p.parts]
    checksums = {}
    with zipfile.ZipFile(out / 'soff-a-candidate.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            # 前端压缩到独立frontend目录；ETL保留从根目录python -m etl的路径。
            relative = Path('frontend') / path.relative_to(FRONTEND) if path.is_relative_to(FRONTEND) else path.relative_to(ROOT)
            data = path.read_bytes()
            archive.writestr(relative.as_posix(), data)
            checksums[relative.as_posix()] = hashlib.sha256(data).hexdigest()
        archive.writestr('RUN.md', '# A组候选制品\n\n前端：python3 -m http.server 4174 --directory frontend\nETL：python3 -m etl --help，完整示例见etl/README.md。\n\n前端采用内存模拟数据，ETL使用本地SQLite。两者尚未接通后端，不是完整生产系统，不含真实公开成果或认证/ES服务。静态站点可交Web服务器托管；ETL数据路径需另配置且避免公开。\n')
        archive.writestr('SHA256SUMS.json', json.dumps(checksums, indent=2))
    return {'name': 'package', 'files': len(checksums), 'sha256': hashlib.sha256((out / 'soff-a-candidate.zip').read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    try:
        validate_output(out)
    except ValueError as exc:
        parser.error(str(exc))
    out.mkdir(parents=True)
    (out / 'logs').mkdir()
    report = {'spec': 'SPEC-M5-VERIFY-A-001', 'status': 'running', 'python': platform.python_version(),
              'system': platform.system(), 'steps': [], 'gaps': [
                  'No implemented backend authentication/search/claim API in this A snapshot',
                  'Frontend is an isolated in-memory mock, not connected to ETL',
                  'CodeArts account/pipeline and cloud deployment not executed',
              ]}
    try:
        _, report['git_commit'] = command(out, 'git-head', ['git', 'rev-parse', 'HEAD'])
        report['git_commit'] = report['git_commit'].strip()
        _, report['git_status'] = command(out, 'git-status', ['git', 'status', '--porcelain'])
        step, _ = command(out, 'verifier-tests', [sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'scripts', '-p', 'test_*.py', '-v'])
        report['steps'].append(step)
        report['steps'].append(etl_tests(out))
        node = shutil.which('node')
        require(node is not None, '需要Node.js执行前端原有测试')
        tests = sorted(str(p) for p in (FRONTEND / 'test').glob('*.test.mjs'))
        require(bool(tests), '未发现前端测试，不能视为通过')
        step, stdout = command(out, 'frontend-tests', [node, '--test', *tests])
        report['steps'].append(step)
        report['steps'].append(cli_smoke(out))
        step, stdout = command(out, 'capacity-10000', [sys.executable, '-B', '-m', 'etl.tests.benchmark', '--rows', '10000'])
        capacity = json.loads(stdout)
        require(capacity['simulated_count'] == 10000 and capacity['real_public_count'] == 0, '容量统计口径不符')
        step['result'] = capacity
        report['steps'].append(step)
        report['steps'].append(frontend_http())
        report['steps'].append(package(out))
        report['status'] = 'passed'
    except Exception as exc:
        report['status'] = 'failed'
        report['error'] = f'{type(exc).__name__}: {exc}'
    write_json(out / 'verification.json', report)
    print(json.dumps({'status': report['status'], 'output': str(out), 'error': report.get('error')}, ensure_ascii=False))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
