from contextlib import redirect_stdout, redirect_stderr
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import shlex
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
import zipfile

from meteodock import cli, dwd, gui_sources
from meteodock.dwd_web import Server
from meteodock.radar import Radar
from test_dwd import Fixture, DAILY, SELECT


class StubReader:
    def describe(self):
        return {'selectors': ['start', 'end']}

    def write(self, selection, staging):
        (staging / 'native.csv').write_text('rain_mm\n1.5\n')
        return {'format': 'csv', 'selection': dict(selection), 'files': {'data': 'native.csv'}}


class GuiSourcesTest(unittest.TestCase):
    def test_command_is_executable_by_the_actual_cli_and_does_not_fetch_while_generating(self):
        fixture = Fixture()
        with patch.object(dwd, 'directory_files', side_effect=fixture.listing), patch.object(dwd.feed, 'fetch', side_effect=fixture.fetch):
            generated = gui_sources.command({'product': DAILY, 'selection': SELECT, 'action': 'read'})
            self.assertEqual(fixture.urls, [])
            self.assertFalse(generated['executed'])
            output, error = io.StringIO(), io.StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                result = cli.main(shlex.split(generated['command'])[1:])
            self.assertEqual(result, 0)
            self.assertIn('850', output.getvalue())
            self.assertEqual(json.loads(error.getvalue())['row_counts_by_station'], {'00044': 2})

    def test_cli_shell_quoting_preserves_paths_and_does_not_add_commands(self):
        output = "./phase one/'quoted';$(touch should-not-exist)"
        generated = gui_sources.command({'product': DAILY, 'selection': SELECT, 'action': 'export', 'output': output})
        self.assertEqual(shlex.split(generated['command']), generated['argv'])
        self.assertEqual(generated['argv'][-1], output)

    def test_each_existing_product_has_a_command_and_retrieval_is_explicit(self):
        selections = {'dwd.icon-d2': {'field': 'TOT_PREC', 'run': '2026-12-12T00:00Z', 'lead_minutes': '60,120'},
                      'dwd.icon-d2-forecast': {'run': 'latest'},
                      **{p: {'start': '2026-12-01T00:50Z', 'end': '2026-12-01T01:50Z'} for p in gui_sources.OBSERVATIONS}}
        for product, selection in selections.items():
            body = {'product': product, 'selection': selection, 'archive': '/archive with spaces', 'action': 'export'}
            result = gui_sources.command(body)
            self.assertEqual(result['argv'][1], 'export')
            self.assertEqual(shlex.split(result['command']), result['argv'])
            if product in gui_sources.OBSERVATIONS:
                self.assertEqual(gui_sources.command(body | {'collect_missing': True})['argv'][1], 'ensure-observations')
        with self.assertRaises(ValueError):
            gui_sources.command({'product': 'dwd.icon-d2-forecast', 'selection': {'run': 'latest'}, 'archive': '/archive', 'collect_missing': True})
        with self.assertRaisesRegex(ValueError, 'no implemented'):
            gui_sources.command({'product': 'pamore', 'selection': {}})

    def test_generated_archive_command_uses_the_native_export_cli(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'archive space'; archive.mkdir()
            output = root / 'result space'
            generated = gui_sources.command({'product': 'dwd.radolan-rw', 'archive': str(archive),
                'selection': {'start': '2026-12-01T00:50Z', 'end': '2026-12-01T01:50Z'}, 'output': str(output)})
            with patch.object(Radar, 'write', autospec=True, side_effect=lambda reader, selection, staging: StubReader().write(selection, staging)), redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(shlex.split(generated['command'])[1:]), 0)
            self.assertEqual(json.loads((output / 'manifest.json').read_text())['product'], 'dwd.radolan-rw')

    def test_gui_lists_status_generates_commands_and_exports_archive_bundles(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / 'archive'; archive.mkdir()
            readers = {product: StubReader() for product in gui_sources.ARCHIVE_PRODUCTS}
            with patch.object(gui_sources, 'archive_readers', return_value=readers):
                with Server(('127.0.0.1', 0), archive=archive) as server:
                    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
                    try:
                        conn = HTTPConnection('127.0.0.1', server.server_port, timeout=15)
                        conn.request('GET', '/api/products'); response = conn.getresponse(); result = json.loads(response.read())
                        self.assertEqual(sum(s['status'] == 'implemented' for s in result['sources']), 6)
                        self.assertTrue(any(s['id'] == 'open-meteo' and s['status'] == 'consumer_only' for s in result['sources']))
                        conn.request('GET', '/gui.js'); response = conn.getresponse(); self.assertEqual(response.status, 200); self.assertIn(b'clipboard.writeText', response.read())
                        headers = {'Content-Type': 'application/json'}
                        body = {'product': 'dwd.radolan-rw', 'selection': {'start': '2026-12-01T00:50Z', 'end': '2026-12-01T01:50Z'}}
                        conn.request('POST', '/api/archive', '{}', headers); response = conn.getresponse(); self.assertEqual(response.status, 200); response.read()
                        conn.request('POST', '/api/command', json.dumps(body), headers); response = conn.getresponse(); self.assertEqual(response.status, 200); self.assertIn('meteodock export', json.loads(response.read())['command'])
                        conn.request('POST', '/api/preview', json.dumps(body), headers); response = conn.getresponse(); self.assertEqual(response.status, 200); result = json.loads(response.read()); self.assertEqual(result['data_kind'], 'bundle')
                        conn.request('POST', '/api/bundle', json.dumps(body), headers); response = conn.getresponse(); self.assertEqual(response.status, 200)
                        with zipfile.ZipFile(io.BytesIO(response.read())) as bundle:
                            self.assertIn('meteodock-bundle/manifest.json', bundle.namelist())
                        self.assertEqual(list(archive.iterdir()), [])
                        conn.close()
                    finally:
                        server.shutdown(); thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
