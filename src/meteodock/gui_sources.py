"""GUI source status, native archive adapters and shell-safe CLI equivalents."""
from argparse import Namespace
from pathlib import Path
import shlex

from .dwd import PRODUCTS, boundary, station_id

ARCHIVE_PRODUCTS = {'dwd.icon-d2', 'dwd.icon-d2-forecast', 'dwd.radolan-yw',
                    'dwd.radolan-rw', 'dwd.stations-rs05'}
OBSERVATIONS = {'dwd.radolan-yw', 'dwd.radolan-rw', 'dwd.stations-rs05'}
SOURCES = [
    {'id': 'stations', 'title': 'DWD station observations · direct access', 'status': 'implemented', 'mode': 'direct',
     'detail': 'Daily, hourly, 10-minute and 5-minute native station product families. Individual and bulk selection.'},
    {'id': 'dwd.icon-d2', 'title': 'DWD ICON-D2 · meteorological fields', 'status': 'implemented', 'mode': 'archive',
     'detail': 'Verified fields, model starts and lead times from your configured native-grid archive. The collector supplies the archive.'},
    {'id': 'dwd.icon-d2-forecast', 'title': 'DWD ICON-D2 · 48-hour precipitation forecast', 'status': 'implemented', 'mode': 'archive',
     'detail': 'Complete deterministic precipitation runs at 15-minute leads. Latest requires a fresh, complete run; an explicit start can replay a retained run.'},
    {'id': 'dwd.radolan-yw', 'title': 'DWD RADOLAN YW · 5-minute radar', 'status': 'implemented', 'mode': 'archive',
     'detail': 'Native radar precipitation and flags. Read collected data or explicitly retrieve missing inputs into the selected archive.'},
    {'id': 'dwd.radolan-rw', 'title': 'DWD RADOLAN RW · hourly radar', 'status': 'implemented', 'mode': 'archive',
     'detail': 'Native hourly radar precipitation and flags. UTC boundaries are at HH:50.'},
    {'id': 'dwd.stations-rs05', 'title': 'DWD RS_05 · collected precipitation windows', 'status': 'implemented', 'mode': 'archive',
     'detail': 'Existing five-minute station-window contract and archived area. The direct station source above supports individual native CDC selection.'},
    {'id': 'open-meteo', 'title': 'Open-Meteo Historical Forecast', 'status': 'consumer_only',
     'detail': 'Stored monthly inputs have a HyMoSim consumer reader. A MeteoDock catalog/bundle connector is not implemented.'},
    {'id': 'pamore', 'title': 'DWD SKY / PAMORE', 'status': 'planned', 'detail': 'Historical ICON deliveries and backfill; access, coverage and a connector remain open.'},
    {'id': 'rebase', 'title': 'Rebase ICON-D2', 'status': 'planned', 'detail': 'Earlier historical ICON data; actual coverage and connector acceptance remain open.'},
    {'id': 'icon-dream-eu', 'title': 'ICON-DREAM-EU', 'status': 'planned', 'detail': 'Separate hourly reanalysis on demand; connector not implemented.'},
    {'id': 'ruc-eps', 'title': 'DWD ICON-D2-RUC-EPS', 'status': 'investigated', 'detail': 'Ensemble source probes exist. Member delivery and continuous archive coverage are not implemented.'},
    {'id': 'c-laef', 'title': 'GeoSphere C-LAEF AlpeAdria', 'status': 'investigated', 'detail': 'A point probe exists. Cropped ensemble-field retrieval and history remain open.'},
    {'id': 'radar-rv', 'title': 'DWD Radar RV', 'status': 'planned', 'detail': 'Radar nowcast candidate; not an implemented product reader.'},
    {'id': 'radklim', 'title': 'DWD RADKLIM', 'status': 'planned', 'detail': 'Reprocessed radar-history candidate; product/version and connector remain open.'},
    {'id': 'comparisons', 'title': 'Further ensemble comparisons', 'status': 'investigated',
     'detail': 'ICON-D2-EPS, KNMI/DMI HARMONIE, Météo-France PEAROME, ČHMÚ ALADIN, MeteoSwiss ICON-CH and ECMWF IFS ENS are reviewed candidates, not implemented connectors.'},
]


def archive_readers(archive):
    from .forecast import IconForecast
    from .icon_product import IconD2
    from .radar import Radar
    from .stations import Stations
    return {'dwd.icon-d2': IconD2(archive), 'dwd.icon-d2-forecast': IconForecast(archive),
            'dwd.radolan-yw': Radar(archive, 'yw'), 'dwd.radolan-rw': Radar(archive, 'rw'),
            'dwd.stations-rs05': Stations(archive)}


def archive_path(body, default=None):
    value = body.get('archive') or default
    if not value:
        raise ValueError('Choose an existing MeteoDock archive or start the GUI with --archive')
    if not isinstance(value, (str, Path)):
        raise ValueError('Archive must be a filesystem path')
    return Path(value).expanduser()


def inspect_archive(archive):
    if not archive.is_dir():
        raise ValueError('The selected archive directory does not exist')
    result = {}
    for product, reader in archive_readers(archive).items():
        try:
            result[product] = {'description': reader.describe()}
        except (OSError, ValueError, RuntimeError) as exc:
            result[product] = {'error': str(exc)}
    return {'archive': str(archive), 'products': result,
            'note': 'Registration describes a reader; requested coverage is checked when exporting.'}


def export_archive(body, default_archive, output):
    from .catalog import Catalog
    from .cli import _ensure_observations
    product = body['product']
    if product not in ARCHIVE_PRODUCTS:
        raise ValueError('Unsupported archive product')
    archive = archive_path(body, default_archive)
    if not archive.is_dir():
        raise ValueError('The selected archive directory does not exist')
    readers = archive_readers(archive)
    reader = readers[product]
    catalog = Catalog(readers)
    selection = body['selection']
    if body.get('collect_missing', False):
        if product not in OBSERVATIONS:
            raise ValueError('Missing-input retrieval is supported only for radar/station observations; ICON collection uses its configured collector')
        args = Namespace(product=product, archive=archive, output=output, bbox=body.get('bbox') or None,
                         cached_from=None, user_agent='meteodock/0.1')
        return _ensure_observations(args, catalog, reader, selection)
    return catalog.export(product, selection, output)


def command(body, default_archive=None):
    """Generate text only. Never invoke a shell or read provider/archive data."""
    product = body.get('product')
    selection = body.get('selection', {})
    if not isinstance(selection, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in selection.items()):
        raise ValueError('Selection fields must be strings')
    action = body.get('action', 'export')
    if action not in ('read', 'export'):
        raise ValueError('Choose read or export for the CLI command')
    output = body.get('output') or './meteodock-bundle'
    if not isinstance(output, str):
        raise ValueError('CLI output must be a path')
    if product in PRODUCTS:
        if set(selection) - {'start', 'end', 'stations', 'all_stations', 'bbox', 'variables', 'periods'}:
            raise ValueError('Unknown station selector')
        lower = boundary(selection.get('start', ''), product == 'dwd.cdc.daily.kl')
        upper = boundary(selection.get('end', ''), product == 'dwd.cdc.daily.kl')
        if lower >= upper:
            raise ValueError('End must follow start')
        ids = selection.get('stations')
        bulk = selection.get('all_stations', 'false')
        if bulk not in ('true', 'false') or bool(ids) == (bulk == 'true'):
            raise ValueError('Choose station IDs or explicitly select all stations')
        args = ['meteodock', 'dwd', action, product]
        if ids:
            args += ['--stations', ','.join(station_id(s) for s in ids.split(','))]
        else:
            args += ['--all-stations']
        for key in ('start', 'end', 'periods', 'variables', 'bbox'):
            if selection.get(key):
                args += ['--' + key, selection[key]]
        if action == 'export':
            args += ['--output', output]
    elif product in ARCHIVE_PRODUCTS:
        if action != 'export':
            raise ValueError('Archive products use bundle export, preserving native NetCDF/CSV payloads')
        archive = str(archive_path(body, default_archive))
        collect = body.get('collect_missing', False)
        if type(collect) is not bool:
            raise ValueError('The missing-input switch must be true or false')
        if collect:
            if product not in OBSERVATIONS or set(selection) != {'start', 'end'}:
                raise ValueError('Missing-input retrieval requires an observation time window')
            args = ['meteodock', 'ensure-observations', product, '--archive', archive,
                    '--start', selection['start'], '--end', selection['end'], '--output', output]
            if body.get('bbox'):
                args += ['--bbox', body['bbox']]
        else:
            expected = {'field', 'run', 'lead_minutes'} if product == 'dwd.icon-d2' else {'run'} if product == 'dwd.icon-d2-forecast' else {'start', 'end'}
            if set(selection) != expected or not all(selection.values()):
                raise ValueError('Complete the native source selectors')
            args = ['meteodock', 'export', product, '--archive', archive]
            for key, value in selection.items():
                args += ['--select', key + '=' + value]
            args += ['--output', output]
    else:
        raise ValueError('This source has no implemented MeteoDock connector')
    return {'argv': args, 'command': shlex.join(args), 'executed': False}
