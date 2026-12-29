"""Admin-only bridge to the A pipeline. Never expose paths or source records."""
import hashlib
import re
from pathlib import Path

from etl.management import TaskManager
from etl.pipeline import TaskError
from etl.sources import SourceError, load_manifest


class Collection:
    def __init__(self, folder, store):
        allowed = {}
        for path in sorted(Path(folder).glob('*/manifest.json')):
            manifest = load_manifest(path)
            if not all(s.approved and not s.is_simulated for s in manifest.sources):
                raise ValueError('only approved real inputs may be registered')
            allowed[path.parent.name] = path
        if not allowed:
            raise ValueError('empty collection registry')
        self.jobs = TaskManager(store, allowed)

    def overview(self):
        items = []
        for job in self.jobs.list(limit=20)['items']:
            report = self.jobs.inspect(job['id'], report=True)
            result = report['published'] or {}
            items.append(dict(id=job['id'], scope=job['scope'], status=report['status'],
                              checkpoint=report['checkpoint'], batches=report['committed_batches'],
                              real=result.get('real_public_count'), simulated=result.get('simulated_count'),
                              issues=report['issues']))
        return dict(inputs=self.jobs.available()['items'], items=items)

    def change(self, op, target, nonce):
        if op == 'create':
            if not re.fullmatch('[0-9a-f]{32}', nonce):
                raise TaskError('invalid request')
            key = hashlib.sha256((target+':'+nonce).encode()).hexdigest()
            return self.jobs.create(target, request_key=key, batch_size=500)
        if not re.fullmatch('[0-9a-f]{32}', target):
            raise TaskError('invalid task')
        if op == 'stop':
            return self.jobs.stop(target)
        if op in ('start', 'resume'):
            return self.jobs.launch(target, resume=op == 'resume')
        raise TaskError('unknown operation')


INVALID = (TaskError, SourceError)
