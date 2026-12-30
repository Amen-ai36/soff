import json
import sqlite3
import unittest
import http.client
from pathlib import Path
import tempfile
from unittest.mock import patch

import frozen
import course_perf


class DistributionTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE verified(lock,scope,counts,source_hash)')
        self.db.execute('INSERT INTO verified VALUES (?,?,?,?)',
                        (frozen.LOCK, frozen.VERSION, json.dumps(frozen.TYPES), frozen.SOURCE_HASH))
        self.db.execute('CREATE TABLE work(wid PRIMARY KEY,kind,year)')
        self.db.executemany('INSERT INTO work VALUES(?,?,?)', [
            ('1','paper',2019),('2','project',2019),('3','award',2020),('4','paper',2021)])
        self.url = ('/api/v1/statistics/distributions?scope=' + frozen.VERSION +
                    '&data_version=' + frozen.VERSION + '&simulated=false&dimension=type')

    def test_same_release(self):
        code, obj = frozen.dispatch(self.db,self.url)
        self.assertEqual(code, 200)
        self.assertEqual(obj['denominator'], frozen.TOTAL)
        self.assertEqual({g['id']:g['count'] for g in obj['groups']}, frozen.TYPES)
        self.assertAlmostEqual(sum(g['share'] for g in obj['groups']), 1)
        self.assertEqual(obj['unknown_count'], 0)
        self.assertEqual(obj['data_version'], frozen.VERSION)

    def test_private_http_boundaries(self):
        self.db.execute("ALTER TABLE work ADD COLUMN body TEXT DEFAULT '{}'")
        self.db.execute("ALTER TABLE work ADD COLUMN ref TEXT")
        self.db.execute("ALTER TABLE work ADD COLUMN source TEXT DEFAULT 'test'")
        self.db.execute("UPDATE work SET wid=?, body=? WHERE wid='1'",
                        ('f'*64, json.dumps(dict(title='demo'))))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'mock.sqlite'
            with sqlite3.connect(path) as other:
                self.db.commit()
                self.db.backup(other)
            other.close()
            release=object.__new__(course_perf.Release)
            release.path=path
            release.updated='2026-12-29T08:00:00Z'
            release.dates={'test':release.updated}
            url='/api/v1/statistics/distributions?dimension=type'
            with patch.object(release,'guard') as guard, course_perf.serve(release) as (port,token):
                client=http.client.HTTPConnection('127.0.0.1',port,timeout=4)
                try:
                    def get(uri,credential=token):
                        client.request('GET',uri,headers={'X-Course':credential})
                        r=client.getresponse()
                        return r.status,json.load(r)
                    self.assertEqual(get(url,'missing')[0],403)
                    self.assertEqual(get(url+'&simulated=true')[0],400)
                    self.assertEqual(get(url+'&query_context=stale')[0],409)
                    works='/api/v1/works'
                    status,page=get(works+'?type=paper&year_to=2019')
                    self.assertEqual(status,200)
                    row=page['items'][0]
                    with patch.object(course_perf,'parse_qsl',side_effect=ValueError('empty field')):
                        self.assertEqual(get(works+'/'+row['work_id']),(200,row))
                    self.assertEqual(get(works+'/'+row['work_id']+'?bad')[0],400)
                    self.assertEqual(get(works+'/'+'e'*64)[0],404)
                    with patch.object(frozen,'connect',side_effect=ValueError('unverified')):
                        self.assertEqual(get(url)[0],503)
                    status,obj=get(url+'&year_from=2019&year_to=2021&type=paper')
                    self.assertEqual(status,200)
                    self.assertEqual(obj['denominator'],2)
                    self.assertEqual(len(obj['groups']),4)
                    guard.side_effect=[None,OSError('revoked')]
                    self.assertEqual(get(url)[0],503)
                finally:
                    client.close()

    def test_filters_and_context(self):
        code, obj = frozen.dispatch(self.db,self.url+'&year_from=2019&year_to=2020')
        self.assertEqual(code, 200)
        self.assertEqual(obj['denominator'], 3)
        self.assertEqual([g['rank'] for g in obj['groups']], [1,1,1,4])
        self.assertEqual(frozen.dispatch(self.db,self.url+'&query_context='+obj['query_context'])[0],409)
        _, obj = frozen.dispatch(self.db,self.url+'&year_from=2025')
        self.assertTrue(all(g['share'] is None for g in obj['groups']))

    def test_rejects_wrong_scope_and_unknown_filter(self):
        for uri, expected in [(self.url.replace('simulated=false','simulated=true'),400),
                              (self.url.replace('data_version=','data_version=old'),409),
                              (self.url.replace('dimension=type','dimension=field'),400),
                              (self.url+'&extra=1',400), (self.url+'&type=grape',400),
                              (self.url+'&type=paper&type=paper',400)]:
            self.assertEqual(frozen.dispatch(self.db,uri)[0], expected)
        self.db.execute("UPDATE verified SET counts='{}'")
        self.assertEqual(frozen.dispatch(self.db,self.url)[0],503)
