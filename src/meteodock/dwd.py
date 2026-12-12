"""On-demand DWD CDC station observations; persistence is a consumer choice."""
from __future__ import annotations

import csv
from contextlib import contextmanager
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import zipfile

from . import feed
from .observations import DWD, MissingCoverage, directory_files

BASE = DWD + '/climate_environment/CDC/observations_germany/climate'
REFERENCE = 'https://github.com/gisma/meteoGermany/tree/031efc323b8f8626db656d8acf5f758737083e0b'
FIELDS = {
    'daily/kl': ['RSK', 'SDK', 'NM', 'UPM', 'TXK', 'TNK', 'TMK', 'TGK', 'VPM', 'PM', 'FX', 'FM', 'RSKF', 'SHK_TAG'],
    'hourly/air_temperature': ['TT_TU', 'RF_TU'],
    'hourly/precipitation': ['R1', 'RS_IND', 'WRTR'],
    'hourly/pressure': ['P', 'P0'],
    'hourly/moisture': ['ABSF_STD', 'DD_STD', 'RF_STD', 'P_STD', 'TD_STD', 'TT_STD'],
    'hourly/dew_point': ['TT', 'TD'],
    'hourly/cloudiness': ['V_N', 'V_N_I'],
    'hourly/sun': ['SD_SO'],
    'hourly/solar': ['ATMO_STRAHL', 'FD_STRAHL', 'FG_STRAHL', 'SD_STRAHL', 'ZENIT'],
    'hourly/soil_temperature': ['V_TE002', 'V_TE005', 'V_TE010', 'V_TE020', 'V_TE050', 'V_TE100'],
    'hourly/wind': ['F', 'D'],
    'hourly/extreme_wind': ['FX_911', 'FX_912', 'FX_913'],
    '10_minutes/air_temperature': ['PP_10', 'TT_10', 'TM5_10', 'RF_10', 'TD_10'],
    '10_minutes/precipitation': ['RWS_DAU_10', 'RWS_IND_10', 'RWS_10'],
    '10_minutes/solar': ['DS_10', 'GS_10', 'SD_10', 'LS_10'],
    '10_minutes/wind': ['FF_10', 'DD_10'],
    '10_minutes/extreme_temperature': ['TX_10', 'TN_10', 'TM5_10'],
    '10_minutes/extreme_wind': ['FX_10', 'FNX_10', 'FMX_10', 'DX_10'],
    '5_minutes/precipitation': ['RS_05'],
}
PRODUCTS = {f'dwd.cdc.{path.replace("/", ".")}': path for path in FIELDS}
ROW_META = ('source_id', 'source_period')
STATION_FIELDS = ('station_id', 'available_from', 'available_to', 'elevation_m', 'latitude', 'longitude', 'name', 'region')


def text(content):
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        return content.decode('cp1252')


def station_id(value):
    if not re.fullmatch(r'\d{1,5}', str(value)):
        raise ValueError(f'invalid DWD station ID: {value!r}')
    return str(value).zfill(5)


def parse_stations(content):
    """Keep the provider coordinates/heights; never apply regional buffers."""
    result = {}
    pattern = re.compile(r'^\s*(\d{1,5})\s+(\d{8})\s+(\d{8})\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(.+)$')
    for line in text(content).splitlines():
        match = pattern.match(line)
        if not match:
            continue
        sid, first, last, height, latitude, longitude, tail = match.groups()
        sid = station_id(sid)
        name, *rest = re.split(r'\s{2,}', tail.strip())
        row = dict(zip(STATION_FIELDS, (sid, first, last, height, latitude, longitude, name, rest[0] if rest else '')))
        if not (-90 <= float(latitude) <= 90 and -180 <= float(longitude) <= 180 and math.isfinite(float(height))):
            raise ValueError(f'invalid DWD coordinates/height for {sid}')
        # A reference station list is not a full station-location history.
        if sid not in result or last > result[sid]['available_to']:
            result[sid] = row
    if not result:
        raise ValueError('DWD station description contains no usable station records')
    return result


def label(value):
    formats = {8: '%Y%m%d', 10: '%Y%m%d%H', 12: '%Y%m%d%H%M', 14: '%Y%m%d%H%M%S'}
    if not value.isdigit() or len(value) not in formats:
        raise ValueError(f'unsupported DWD reference label: {value!r}')
    return datetime.strptime(value, formats[len(value)]).replace(tzinfo=timezone.utc)


def boundary(value, daily):
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return datetime.strptime(value, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    if daily:
        raise ValueError('daily selectors use provider reference dates YYYY-MM-DD')
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise ValueError('subdaily selectors require an explicit time zone')
    return moment.astimezone(timezone.utc)


def describe(product):
    if product not in PRODUCTS:
        raise ValueError(f'unsupported DWD product: {product!r}')
    path = PRODUCTS[product]
    resolution, group = path.split('/')
    return {'kind': 'point_observations', 'provider': 'Deutscher Wetterdienst',
            'product': product, 'resolution': resolution, 'group': group,
            'provider_url': f'{BASE}/{path}/', 'suggested_variables': FIELDS[path],
            'selectors': ['start', 'end', 'stations', 'all_stations', 'bbox', 'variables', 'periods'],
            'storage': 'temporary retrieval; explicit export creates a project snapshot',
            'value_handling': 'native DWD columns/values/quality flags; no interpolation or aggregation'}


class Observations:
    def __init__(self, product, *, user_agent='meteodock/0.1', include_source_zips=False):
        self.product = product
        self.info = describe(product)
        self.user_agent = user_agent
        self.include_source_zips = include_source_zips

    def describe(self):
        return self.info

    def inventory(self, periods=('historical', 'recent')):
        """Query DWD listings/metadata, without downloading observation ZIPs."""
        allowed = {'historical', 'recent'}
        if self.info['resolution'] in ('5_minutes', '10_minutes'):
            allowed.add('now')
        if not periods or len(set(periods)) != len(periods) or set(periods) - allowed:
            raise ValueError(f'choose distinct source periods from {sorted(allowed)}')
        stations, listings, descriptions = {}, {}, []
        for period in periods:
            url = self.info['provider_url'] + period + '/'
            try:
                names = directory_files(url, self.user_agent)
            except feed.NotAvailable:
                listings[period] = []
                continue
            listings[period] = names
            for name in names:
                if 'beschreibung_stationen' in name.lower() and name.lower().endswith('.txt'):
                    download = feed.fetch(url + name, self.user_agent)
                    descriptions.append(download)
                    for sid, row in parse_stations(download.content).items():
                        if sid not in stations:
                            stations[sid] = row
                        else:
                            first = min(row['available_from'], stations[sid]['available_from'])
                            last = max(row['available_to'], stations[sid]['available_to'])
                            if row['available_to'] >= stations[sid]['available_to']:
                                stations[sid] = row
                            stations[sid] = {**stations[sid], 'available_from': first, 'available_to': last}
        if not stations:
            raise MissingCoverage('no DWD station description is available for this product and source selection')
        return stations, listings, descriptions

    @contextmanager
    def query(self, selection):
        allowed = {'start', 'end', 'stations', 'all_stations', 'bbox', 'variables', 'periods'}
        if set(selection) - allowed or not {'start', 'end'} <= set(selection):
            raise ValueError('use documented DWD selectors, including start and end')
        lower = boundary(selection['start'], self.info['resolution'] == 'daily')
        upper = boundary(selection['end'], self.info['resolution'] == 'daily')
        if lower >= upper:
            raise ValueError('end must follow start; end is exclusive')
        periods = selection.get('periods', 'historical,recent').split(',')
        explicit = selection.get('stations', '')
        all_stations = selection.get('all_stations', 'false')
        if all_stations not in ('true', 'false') or bool(explicit) == (all_stations == 'true'):
            raise ValueError('select station IDs or explicitly set all_stations=true')
        inventory, listings, descriptions = self.inventory(periods)
        # Preserve source documentation rather than guessing units or interval meanings.
        for name in directory_files(self.info['provider_url'], self.user_agent):
            if name.startswith('DESCRIPTION') and name.lower().endswith('.pdf'):
                descriptions.append(feed.fetch(self.info['provider_url'] + name, self.user_agent))
        ids = sorted({station_id(s) for s in explicit.split(',')}) if explicit else sorted(inventory)
        unknown = set(ids) - set(inventory)
        if unknown:
            raise ValueError(f'stations not listed for this DWD product: {sorted(unknown)}')
        if 'bbox' in selection:
            bounds = [float(v) for v in selection['bbox'].split(',')]
            if len(bounds) != 4 or not (-180 <= bounds[0] < bounds[2] <= 180 and -90 <= bounds[1] < bounds[3] <= 90):
                raise ValueError('bbox must be west,south,east,north in geographic degrees')
            ids = [sid for sid in ids if bounds[0] <= float(inventory[sid]['longitude']) <= bounds[2]
                   and bounds[1] <= float(inventory[sid]['latitude']) <= bounds[3]]
        if not explicit:
            ids = [sid for sid in ids if label(inventory[sid]['available_from']) < upper
                   and label(inventory[sid]['available_to']).date() >= lower.date()]
        if not ids:
            raise MissingCoverage('no stations match the requested selection')
        wanted = set(ids)
        variables = selection.get('variables', '').split(',') if selection.get('variables') else []
        if len(set(variables)) != len(variables) or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', v) for v in variables):
            raise ValueError('variables must be distinct native DWD column names')
        with TemporaryDirectory(prefix='meteodock-dwd-') as tmp:
            root = Path(tmp)
            db = sqlite3.connect(root / 'selection.sqlite3')
            try:
                db.execute('CREATE TABLE observations (station TEXT, stamp TEXT, priority INTEGER, payload TEXT, PRIMARY KEY (station, stamp))')
                sources, fields, conflicts = [], set(), 0
                for period in periods:
                    priority = {'now': 0, 'recent': 1, 'historical': 2}[period]
                    for name in listings[period]:
                        match = re.search(r'(?:^|_)(\d{5})(?:_|\.)', name)
                        if not name.lower().endswith('.zip') or not match or match[1] not in wanted:
                            continue
                        sid = match[1]
                        dates = re.search(r'_(\d{8})_(\d{8})_', name)
                        if dates and (label(dates[1]) >= upper or label(dates[2]).date() < lower.date()):
                            continue
                        download = feed.fetch(self.info['provider_url'] + period + '/' + name, self.user_agent)
                        source = {'source_id': str(len(sources) + 1), 'period': period, 'url': download.url, 'sha256': download.sha256,
                                  'retrieved_utc': download.retrieved_utc, 'bytes': len(download.content)}
                        sources.append(source)
                        if self.include_source_zips:
                            (root / f'{len(sources):05d}_{name}').write_bytes(download.content)
                        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
                            members = [m for m in archive.infolist() if Path(m.filename).name.lower().startswith('produkt_') and m.filename.lower().endswith('.txt')]
                            if not members or len({m.filename for m in members}) != len(members):
                                raise ValueError(f'no unique DWD observation product found in {name}')
                            for member in members:
                                with archive.open(member) as raw:
                                    reader = csv.DictReader(io.StringIO(text(raw.read())), delimiter=';')
                                    if not reader.fieldnames:
                                        raise ValueError(f'missing DWD observation header in {name}')
                                    reader.fieldnames = [v.strip() for v in reader.fieldnames]
                                    if not {'STATIONS_ID', 'MESS_DATUM'} <= set(reader.fieldnames) or set(reader.fieldnames) & set(ROW_META):
                                        raise ValueError(f'unsupported DWD observation schema in {name}')
                                    fields.update(f for f in reader.fieldnames if f != 'eor')
                                    for original in reader:
                                        if None in original or any(v is None for v in original.values()):
                                            raise ValueError(f'incomplete DWD observation record in {name}')
                                        row = {k: v.strip() for k, v in original.items() if k != 'eor'}
                                        if station_id(row['STATIONS_ID']) != sid:
                                            raise ValueError(f'DWD station ID does not match ZIP name {name}')
                                        when = label(row['MESS_DATUM'])
                                        if not lower <= when < upper:
                                            continue
                                        row['STATIONS_ID'] = sid
                                        key = sid, when.isoformat()
                                        previous = db.execute('SELECT priority, payload FROM observations WHERE station=? AND stamp=?', key).fetchone()
                                        if previous:
                                            old = json.loads(previous[1])
                                            old_values = {k: v for k, v in old.items() if k not in ROW_META}
                                            if old_values != row:
                                                if previous[0] == priority:
                                                    raise ValueError(f'conflicting DWD rows in the same source period for {sid} {when.isoformat()}')
                                                conflicts += 1
                                            if previous[0] >= priority:
                                                continue
                                        row.update(source_id=source['source_id'], source_period=period)
                                        db.execute('INSERT OR REPLACE INTO observations VALUES (?,?,?,?)', (*key, priority, json.dumps(row)))
                if set(variables) - fields:
                    raise ValueError(f'variables absent from the returned DWD product: {sorted(set(variables) - fields)}')
                counts = dict(db.execute('SELECT station, COUNT(*) FROM observations GROUP BY station'))
                if not counts:
                    raise MissingCoverage('no DWD observation rows match the requested time window')
                data_fields = variables or sorted(fields - {'STATIONS_ID', 'MESS_DATUM'})
                quality_fields = sorted(f for f in fields if (f in ('QN', 'QB') or f.startswith(('QN_', 'QB_'))) and f not in data_fields)
                columns = list(dict.fromkeys(['STATIONS_ID', 'MESS_DATUM', *data_fields, *quality_fields, *ROW_META]))
                metadata = {**self.info, 'selection': dict(selection), 'selected_station_ids': ids,
                            'row_counts_by_station': counts, 'stations_without_rows': sorted(set(ids) - set(counts)),
                            'conflicting_cross_period_rows': conflicts,
                            'overlap_policy': 'historical > recent > now; unequal duplicates within one period fail',
                            'time_selection': 'start inclusive, end exclusive, applied to native reference labels',
                            'time_reference': 'provider reference date, not an asserted UTC interval' if self.info['resolution'] == 'daily' else 'provider UTC timestamp; variable interval meaning remains in DWD documentation',
                            'missing_values': 'native -999 preserved; missing rows remain absent, no gap filling',
                            'quality_policy': 'native QN/QB preserved without numeric ranking or filtering',
                            'data_sources': sources,
                            'metadata_sources': [{'url': d.url, 'sha256': d.sha256, 'retrieved_utc': d.retrieved_utc}
                                                 for d in descriptions],
                            'provider_terms_url': 'https://www.dwd.de/copyright', 'attribution': 'Deutscher Wetterdienst, Climate Data Center',
                            'local_provider_archive_created': False}
                yield Selection(db, root, columns, metadata, inventory, sources, descriptions)
            finally:
                db.close()

    def write(self, selection, staging):
        with self.query(selection) as result:
            result.write_csv(staging / 'observations.csv')
            _csv(staging / 'stations.csv', STATION_FIELDS,
                 (result.stations[sid] for sid in result.metadata['selected_station_ids']))
            _csv(staging / 'sources.csv', ['source_id', 'period', 'url', 'sha256', 'retrieved_utc', 'bytes'], result.sources)
            files = {'data': 'observations.csv', 'stations': 'stations.csv', 'sources': 'sources.csv'}
            for index, download in enumerate(result.descriptions):
                suffix = '.pdf' if download.url.lower().endswith('.pdf') else '.txt'
                name = f'provider_description_{index + 1}{suffix}'
                (staging / name).write_bytes(download.content)
                files[f'provider_description_{index + 1}'] = name
            for index, path in enumerate(sorted(result.root.glob('*.zip'))):
                name = 'source_' + path.name
                path.replace(staging / name)
                files[f'source_zip_{index + 1}'] = name
            return {**result.metadata, 'format': 'csv', 'encoding': 'UTF-8', 'delimiter': ',',
                    'explicit_project_snapshot': True, 'files': files}


class Selection:
    def __init__(self, db, root, columns, metadata, stations, sources, descriptions):
        self.db, self.root, self.columns = db, root, columns
        self.metadata, self.stations, self.sources, self.descriptions = metadata, stations, sources, descriptions

    def rows(self, limit=None):
        sql = 'SELECT payload FROM observations ORDER BY station, stamp'
        values = ()
        if limit is not None:
            sql += ' LIMIT ?'
            values = (limit,)
        for (payload,) in self.db.execute(sql, values):
            row = json.loads(payload)
            yield {k: row.get(k, '') for k in self.columns}

    def write_csv(self, destination):
        _csv(destination, self.columns, self.rows())


def _csv(destination, columns, rows):
    if hasattr(destination, 'write'):
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    else:
        with Path(destination).open('w', encoding='utf-8', newline='') as stream:
            _csv(stream, columns, rows)
