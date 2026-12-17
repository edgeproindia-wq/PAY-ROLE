"""eBioServer agent: reads new punches from the eBioServer SQL Server table DeviceLogs and sends them with the existing agent logic."""
import datetime
import json
import os
import sys
import tempfile
import types

from django.test import SimpleTestCase

from .bio_agent import agent, ebio_agent


class FakeCursor:
    def __init__(self, rows, log):
        self.rows, self.log = rows, log

    def execute(self, sql, *args):
        self.log.append((sql, args))

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, rows, log):
        self.rows, self.log, self.closed = rows, log, False

    def cursor(self):
        return FakeCursor(self.rows, self.log)

    def close(self):
        self.closed = True


def fake_pyodbc(rows, log, drivers=('ODBC Driver 17 for SQL Server',)):
    mod = types.ModuleType('pyodbc')
    mod.drivers = lambda: list(drivers)
    mod.connect = lambda conn_str, timeout=0: (log.append(('connect', conn_str)), FakeConn(rows, log))[1]
    return mod


class EbioAgentTests(SimpleTestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cfg_path = os.path.join(self.dir, 'config.json')
        with open(self.cfg_path, 'w') as fh:
            json.dump({'server_url': 'https://example.test', 'api_key': 'k'}, fh)
        self.old = sys.modules.get('pyodbc')

    def tearDown(self):
        if self.old is None:
            sys.modules.pop('pyodbc', None)
        else:
            sys.modules['pyodbc'] = self.old

    def cfg(self):
        old = agent.REQUIRED
        agent.REQUIRED = ebio_agent.NEEDED
        try:
            return agent.load_config(self.cfg_path)
        finally:
            agent.REQUIRED = old

    def test_config_needs_no_device_ip(self):
        c = self.cfg()
        self.assertEqual(c['server_url'], 'https://example.test')

    def test_reads_only_from_cutoff_with_windows_login(self):
        log = []
        when = datetime.datetime(2026, 12, 1, 9, 5)
        sys.modules['pyodbc'] = fake_pyodbc([('101 ', when), (None, when)], log)
        rows = ebio_agent.SqlReader(self.cfg()).read()
        self.assertEqual(rows, [('101', when)])
        conn_str = [x[1] for x in log if x[0] == 'connect'][0]
        self.assertIn('DATABASE=eBioserverNew', conn_str)
        self.assertIn('Trusted_Connection=yes', conn_str)
        sql, args = [x for x in log if x[0] != 'connect'][0]
        self.assertIn('FROM DeviceLogs', sql)
        self.assertIn('WHERE LogDate >= ?', sql)
        self.assertIsInstance(args[0], datetime.datetime)

    def test_sql_login_when_user_given(self):
        log = []
        sys.modules['pyodbc'] = fake_pyodbc([], log)
        c = self.cfg()
        c.update(sql_user='u1', sql_password='p1')
        ebio_agent.SqlReader(c).read()
        conn_str = [x[1] for x in log if x[0] == 'connect'][0]
        self.assertIn('UID=u1', conn_str)
        self.assertNotIn('Trusted_Connection', conn_str)

    def test_no_driver_is_a_clear_error(self):
        sys.modules['pyodbc'] = fake_pyodbc([], [], drivers=())
        with self.assertRaises(agent.AgentError) as cm:
            ebio_agent.SqlReader(self.cfg()).read()
        self.assertIn('ODBC', str(cm.exception))

    def test_main_test_mode_works_and_restores_required(self):
        sys.modules['pyodbc'] = fake_pyodbc([('7', datetime.datetime(2026, 12, 1, 9, 0))], [])
        before = agent.REQUIRED
        code = ebio_agent.main(['--config', self.cfg_path, '--test'], post=lambda *a, **k: (200, {'ok': True, 'device': 'D'}))
        self.assertEqual(code, 0)
        self.assertEqual(agent.REQUIRED, before)

    def test_sends_new_punches_and_moves_state(self):
        when = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(hours=1)
        sys.modules['pyodbc'] = fake_pyodbc([('7', when)], [])
        sent = []

        def post(cfg, method, path, payload=None):
            sent.append((method, path, payload))
            return 200, {'ok': True, 'created': 1}
        c = self.cfg()
        result = agent.run_once(c, ebio_agent.SqlReader(c), post)
        self.assertEqual((result['read'], result['sent']), (1, 1))
        self.assertEqual(sent[0][1], '/api/biometric/punches/')
        self.assertEqual(sent[0][2]['punches'][0]['id'], '7')
        self.assertEqual(agent.load_state(c['state_file']), when)
