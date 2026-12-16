"""Run the Alpaca credential suite on a fresh Windows loopback-only cluster."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = '016_alpaca_credentials.sql'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('postgres_bin', type=Path, help='Path to the PostgreSQL bin directory')
    parser.add_argument('--scratch', type=Path, required=True, help='Existing directory for the transient cluster')
    parser.add_argument('--full-suite', action='store_true', help='Run all backend tests (other DB opt-ins stay off)')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Windows is required for the real DPAPI verification')
    pg_bin = args.postgres_bin.resolve()
    # Do not inherit libpq connection defaults or unrelated database-test opt-ins.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('PG', 'DB_', 'MARKETDESK_TEST_', 'MARKETDESK_ALPACA_'))}
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env.update(DB_HOST='127.0.0.1', DB_PORT=str(port), DB_NAME='marketdesk_test',
               DB_USER='marketdesk_app', DB_PASSWORD='disposable-loopback-only', MARKETDESK_TEST_ALPACA_DB='1',
               MARKETDESK_ALPACA_KEY_ID='', MARKETDESK_ALPACA_SECRET_KEY='')

    def run(program, *options, **kwargs):
        return subprocess.run([str(pg_bin / (program + '.exe')), *options], check=True, env=env, **kwargs)

    with tempfile.TemporaryDirectory(prefix='marketdesk-alpaca-', dir=args.scratch.resolve()) as scratch:
        temp = Path(scratch)
        data = str(temp / 'cluster')
        run('initdb', '-D', data, '-U', 'postgres', '-A', 'trust', '--no-locale', '--encoding=UTF8')
        try:
            with (temp / 'pg_ctl.log').open('wb') as log:
                try:
                    run('pg_ctl', '-D', data, '-l', str(temp / 'postgres.log'), '-o',
                        f'-h 127.0.0.1 -p {port}', '-w', 'start', stdout=log, stderr=subprocess.STDOUT)
                except subprocess.CalledProcessError:
                    print((temp / 'pg_ctl.log').read_text(errors='replace'), file=sys.stderr)
                    if (temp / 'postgres.log').exists():
                        print((temp / 'postgres.log').read_text(errors='replace'), file=sys.stderr)
                    raise

            def psql(database, *options, **kwargs):
                run('psql', '-X', '-w', '-h', '127.0.0.1', '-p', str(port), '-U', 'postgres',
                    '-d', database, '-v', 'ON_ERROR_STOP=1', *options, **kwargs)

            psql('postgres', '-c', 'CREATE ROLE marketdesk_app LOGIN', '-c', 'CREATE DATABASE marketdesk_test')
            for name in ('000_owner.sql', '001_auth.sql', '003_change_pin.sql', MIGRATION, MIGRATION):
                print('Applying', name, flush=True)
                psql('marketdesk_test', '-f', str(ROOT / 'sql' / name))
            # Seed the owner as administrator; this runtime role cannot INSERT owners.
            sys.path.insert(0, str(ROOT))
            from setup_pin import hash_pin

            psql('marketdesk_test', '-v', f'fixture_pin_hash={hash_pin("012345")}', text=True,
                 input="INSERT INTO public.users (id, display_name, pin_hash) VALUES (1, 'Fixture', :'fixture_pin_hash');\n")
            command = [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests']
            if not args.full_suite:
                command += ['-p', 'test_alpaca*.py', '-v']
            subprocess.run(command, cwd=ROOT, env=env, check=True)
        finally:
            if (temp / 'cluster' / 'postmaster.pid').exists():
                run('pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop')


if __name__ == '__main__':
    main()
