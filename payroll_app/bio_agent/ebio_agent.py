"""eBioServer sync agent.

Runs on the office server that has eSSL eBioServer installed. eBioServer already collects the punches from the machines and keeps
them in its SQL Server database (table DeviceLogs). This program reads the NEW punches from that table and sends them to the
payroll site over HTTPS with a secret key (same website API and same key as agent.py). Nothing is changed in eBioServer.

    python ebio_agent.py --config config.json            send new punches (run every 2 minutes)
    python ebio_agent.py --config config.json --test     check the database and the website, send nothing

Needs: Python 3.8+ and   pip install pyodbc   (and the "ODBC Driver 17/18 for SQL Server", or the built-in "SQL Server" driver).
"""
import sys

try:
    from . import agent
except ImportError:                                    # run as a plain script beside agent.py
    import agent

NEEDED = ('server_url', 'api_key')                    # no machine address needed: the punches come from the database
SQL_DEFAULTS = {'sql_server': 'localhost', 'sql_database': 'eBioserverNew', 'sql_user': '', 'sql_password': ''}
DRIVERS = ('ODBC Driver 18 for SQL Server', 'ODBC Driver 17 for SQL Server', 'SQL Server Native Client 11.0', 'SQL Server')


class SqlReader:
    """Reads punches (EmployeeCode, LogDate) from the eBioServer SQL Server database, only from the last-sent time onwards."""

    def __init__(self, cfg):
        self.cfg = cfg
        for key, value in SQL_DEFAULTS.items():
            cfg.setdefault(key, value)

    def _connect(self, pyodbc):
        cfg = self.cfg
        installed = [d for d in pyodbc.drivers()]
        driver = next((d for d in DRIVERS if d in installed), None)
        if not driver:
            raise agent.AgentError('No SQL Server ODBC driver found. Install "ODBC Driver 17 for SQL Server" from Microsoft.')
        parts = ['DRIVER={%s}' % driver, 'SERVER=%s' % cfg['sql_server'], 'DATABASE=%s' % cfg['sql_database']]
        if cfg.get('sql_user'):
            parts += ['UID=%s' % cfg['sql_user'], 'PWD=%s' % cfg['sql_password']]
        else:
            parts.append('Trusted_Connection=yes')
        if driver.endswith('18 for SQL Server'):
            parts.append('TrustServerCertificate=yes')
        return pyodbc.connect(';'.join(parts), timeout=cfg['timeout_seconds'])

    def read(self):
        try:
            import pyodbc
        except ImportError:
            raise agent.AgentError('pyodbc is not installed. Run:  pip install pyodbc')
        import datetime
        last = agent.load_state(self.cfg['state_file'])
        cutoff = last if last is not None else datetime.datetime.now() - datetime.timedelta(days=self.cfg['first_run_days'])
        try:
            conn = self._connect(pyodbc)
        except agent.AgentError:
            raise
        except Exception as exc:
            raise agent.AgentError('Could not connect to the eBioServer database "%s" on "%s" (%s).' % (self.cfg['sql_database'], self.cfg['sql_server'], type(exc).__name__))
        try:
            cur = conn.cursor()
            cur.execute('SELECT EmployeeCode, LogDate FROM DeviceLogs WHERE LogDate >= ? ORDER BY LogDate', cutoff)
            return [(str(code).strip(), when) for code, when in cur.fetchall() if code is not None and when is not None]
        except Exception as exc:
            raise agent.AgentError('Could not read the punches from the table DeviceLogs (%s).' % type(exc).__name__)
        finally:
            try:
                conn.close()
            except Exception:
                pass


def main(argv=None, post=agent.http_request):
    old = agent.REQUIRED
    agent.REQUIRED = NEEDED
    try:
        return agent.main(argv, reader_factory=SqlReader, post=post)
    finally:
        agent.REQUIRED = old


if __name__ == '__main__':
    sys.exit(main())
