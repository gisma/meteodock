import csv
import hashlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
import zipfile

from meteodock import dwd, dwd_cli, feed
from meteodock.catalog import Catalog
from meteodock.dwd_web import Server
from meteodock.observations import MissingCoverage

DAILY = 'dwd.cdc.daily.kl'
TEN = 'dwd.cdc.10_minutes.air_temperature'
SELECT = {'start': '2026-12-01', 'end': '2026-12-03', 'stations': '44', 'variables': 'PM,RSK'}
META = b'Stations_id von_datum bis_datum Stationshoehe geoBreite geoLaenge Stationsname Bundesland\n00044 20000101 20300101 440 50.1000 8.1000 First station  Hessen\n00055 20000101 20300101 550 52.1000 9.1000 Second station  Niedersachsen\n'


def archive(sid='00044', rows=None, subdaily=False):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as target:
        header = 'STATIONS_ID;MESS_DATUM;QN_4;PM;RSK;eor\n'
        records = rows if rows is not None else [('20261201', '850', '2'), ('20261202', '851', '-999')]
        content = header + ''.join(f'{sid};{date};5;{pm};{rain};eor\n' for date, pm, rain in records)
        target.writestr('produkt_test.txt', content)
        target.writestr('Metadaten_Parameter.txt', 'Provider metadata')
    return out.getvalue()


class Fixture:
    def __init__(self):
        self.payloads = {'historical': {'00044': archive()}, 'recent': {'00044': archive(rows=[('20261201', '999', '9')])}}
        self.urls = []

    def listing(self, url, agent):
        end = url.rstrip('/').split('/')[-1]
        if end in self.payloads:
            return ['KL_Beschreibung_Stationen.txt', *[f'tageswerte_KL_{sid}_akt.zip' for sid in self.payloads[end]]]
        return ['DESCRIPTION_test_en.pdf']

    def fetch(self, url, agent):
        self.urls.append(url)
        if url.endswith('.txt'):
            content = META
        elif url.endswith('.pdf'):
            content = b'%PDF-1.0 test source description'
        else:
            period = url.rstrip('/').split('/')[-2]
            sid = url.split('_KL_')[-1][:5]
            content = self.payloads[period][sid]
        return feed.Download(url, content, hashlib.sha256(content).hexdigest(), None, '2026-12-12T10:00:00+00:00')


class DwdTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        first = patch.object(dwd, 'directory_files', side_effect=self.fixture.listing)
        second = patch.object(dwd.feed, 'fetch', side_effect=self.fixture.fetch)
        self.listing = first.start()
        second.start()
        self.addCleanup(first.stop)
        self.addCleanup(second.stop)

    def test_native_values_flags_overlap_provenance_and_temporary_cleanup(self):
        with dwd.Observations(DAILY).query(SELECT) as selected:
            rows = list(selected.rows())
            temporary = selected.root
            self.assertTrue(temporary.exists())
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['STATIONS_ID'], '00044')
            self.assertEqual(rows[0]['PM'], '850')  # Station-level pressure is not sea-level pressure.
            self.assertEqual(rows[1]['RSK'], '-999')
            self.assertEqual(rows[0]['QN_4'], '5')
            self.assertEqual(rows[0]['source_period'], 'historical')
            self.assertEqual(selected.metadata['conflicting_cross_period_rows'], 1)
            self.assertIn('provider reference date', selected.metadata['time_reference'])
            self.assertFalse(selected.metadata['local_provider_archive_created'])
        self.assertFalse(temporary.exists())

    def test_period_order_does_not_change_precedence(self):
        with dwd.Observations(DAILY).query(SELECT | {'periods': 'recent,historical'}) as selected:
            self.assertEqual(next(selected.rows())['PM'], '850')

    def test_project_bundle_is_explicit_atomic_and_self_contained(self):
        with TemporaryDirectory() as temp:
            target = Path(temp) / 'snapshot'
            reader = dwd.Observations(DAILY, include_source_zips=True)
            manifest = json.loads(Catalog({DAILY: reader}).export(DAILY, SELECT, target).read_text())
            self.assertTrue(manifest['explicit_project_snapshot'])
            self.assertTrue(any(f['path'].endswith('.pdf') for f in manifest['files'].values()))
            self.assertTrue(any(f['path'].endswith('.zip') for f in manifest['files'].values()))
            for record in manifest['files'].values():
                self.assertEqual(record['sha256'], hashlib.sha256((target / record['path']).read_bytes()).hexdigest())
            with self.assertRaises(FileExistsError):
                Catalog({DAILY: reader}).export(DAILY, SELECT, target)

    def test_same_period_conflict_fails_without_final_bundle(self):
        self.fixture.payloads['historical']['00044'] = archive(rows=[('20261201', '850', '2'), ('20261201', '999', '2')])
        with TemporaryDirectory() as temp:
            target = Path(temp) / 'snapshot'
            with self.assertRaisesRegex(ValueError, 'same source period'):
                Catalog({DAILY: dwd.Observations(DAILY)}).export(DAILY, SELECT, target)
            self.assertFalse(target.exists())

    def test_bulk_selection_is_explicit_and_unavailable_stations_are_reported(self):
        with self.assertRaisesRegex(ValueError, 'explicitly'):
            with dwd.Observations(DAILY).query({k: v for k, v in SELECT.items() if k != 'stations'}):
                pass
        self.listing.assert_not_called()
        with dwd.Observations(DAILY).query(SELECT | {'stations': '44,55'}) as result:
            self.assertEqual(result.metadata['stations_without_rows'], ['00055'])
        select = {k: v for k, v in SELECT.items() if k != 'stations'}
        with dwd.Observations(DAILY).query(select | {'all_stations': 'true', 'bbox': '8,50,8.5,50.5'}) as result:
            self.assertEqual(result.metadata['selected_station_ids'], ['00044'])

    def test_station_id_mismatch_and_absent_variables_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'variables absent'):
            with dwd.Observations(DAILY).query(SELECT | {'variables': 'UNKNOWN'}):
                pass
        self.fixture.payloads['historical']['00044'] = archive(sid='00055')
        with self.assertRaisesRegex(ValueError, 'station ID'):
            with dwd.Observations(DAILY).query(SELECT):
                pass

    def test_subdaily_filter_normalizes_zones_and_uses_exclusive_end(self):
        self.fixture.payloads = {'historical': {'00044': archive(rows=[('202612011200', '850', '2'), ('202612011210', '850', '3')])}}
        with dwd.Observations(TEN).query({'start': '2026-12-01T13:00+01:00', 'end': '2026-12-01T12:10Z', 'stations': '44', 'periods': 'historical'}) as selected:
            rows = list(selected.rows())
            self.assertEqual([r['MESS_DATUM'] for r in rows], ['202612011200'])
        with self.assertRaisesRegex(ValueError, 'explicit time zone'):
            with dwd.Observations(TEN).query({'start': '2026-12-01T12:00', 'end': '2026-12-02', 'stations': '44'}):
                pass

    def test_subdaily_bare_quality_flag_survives_variable_selection(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, 'w') as archive_file:
            archive_file.writestr('produkt_test.txt', 'STATIONS_ID;MESS_DATUM;QN;TT_10;eor\n00044;202612011200;3;5.5;eor\n')
        self.fixture.payloads = {'recent': {'00044': content.getvalue()}}
        selection = {'start': '2026-12-01', 'end': '2026-12-02', 'stations': '44', 'periods': 'recent', 'variables': 'TT_10'}
        with dwd.Observations(TEN).query(selection) as result:
            row = next(result.rows())
            self.assertEqual(row['TT_10'], '5.5')
            self.assertEqual(row['QN'], '3')

    def test_invalid_queries_and_no_coverage_fail(self):
        for values in ({'start': '2026-12-04'}, {'start': '2026-12-01T00:00Z'}, {'periods': 'now'},
                       {'stations': '../44'}, {'bbox': 'nan,0,1,1'}, {'unknown': 'x'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                with dwd.Observations(DAILY).query(SELECT | values):
                    pass
        with self.assertRaises(MissingCoverage):
            with dwd.Observations(DAILY).query(SELECT | {'start': '2026-11-01', 'end': '2026-11-03'}):
                pass

    def test_catalogue_and_metadata_need_no_archive_or_measurement_download(self):
        self.assertIn(TEN, dwd.PRODUCTS)
        reader = dwd.Observations(DAILY)
        stations, _, _ = reader.inventory()
        self.assertEqual(stations['00044']['elevation_m'], '440')
        self.assertFalse(any(url.endswith('.zip') for url in self.fixture.urls))

    def test_cli_separates_csv_stdout_and_provenance_stderr(self):
        output, error = io.StringIO(), io.StringIO()
        with patch('sys.stdout', output), patch('sys.stderr', error):
            result = dwd_cli.main(['read', DAILY, '--stations', '44', '--start', '2026-12-01', '--end', '2026-12-03'])
        self.assertEqual(result, 0)
        self.assertEqual(len(list(csv.DictReader(io.StringIO(output.getvalue())))), 2)
        self.assertEqual(json.loads(error.getvalue())['row_counts_by_station'], {'00044': 2})

    def test_local_gui_preview_download_and_optional_project_snapshot(self):
        with TemporaryDirectory() as temp:
            with Server(('127.0.0.1', 0), Path(temp) / 'projects') as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=15)
                    connection.request('GET', '/')
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn(b'Choose stations', response.read())
                    connection.request('GET', '/api/products')
                    response = connection.getresponse()
                    self.assertTrue(json.loads(response.read())['project_archiving_available'])
                    headers = {'Content-Type': 'application/json'}
                    body = {'product': DAILY, 'selection': SELECT}
                    connection.request('POST', '/api/preview', json.dumps(body), headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(len(json.loads(response.read())['rows']), 2)
                    connection.request('POST', '/api/bundle', json.dumps(body | {'project': 'phase_1'}), headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    with zipfile.ZipFile(io.BytesIO(response.read())) as archive_file:
                        self.assertIn('dwd-project-bundle/manifest.json', archive_file.namelist())
                    self.assertEqual(len(list((Path(temp) / 'projects/phase_1').glob('*/manifest.json'))), 1)
                    connection.request('POST', '/api/bundle', json.dumps(body | {'project': '../outside'}), headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 400)
                    response.read()
                    connection.request('POST', '/api/preview', json.dumps(body), {'Content-Type': 'application/json', 'Origin': 'http://example.test'})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
                    connection.close()
                finally:
                    server.shutdown()
                    thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
