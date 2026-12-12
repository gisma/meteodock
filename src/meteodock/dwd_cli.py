"""Direct station queries without creating an upstream archive or configuration."""
import argparse
import json
from pathlib import Path
import sys
import zipfile

from .catalog import Catalog
from .dwd import Observations, PRODUCTS, describe
from .feed import DownloadError, NotAvailable


def main(argv=None):
    parser = argparse.ArgumentParser(prog='meteodock dwd', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('products', help='list supported station product families; no network request')
    stations = commands.add_parser('stations', help='query the DWD station catalogue without downloading measurements')
    read = commands.add_parser('read', help='write selected native observations as CSV to stdout; temporary data are removed')
    export = commands.add_parser('export', help='save an explicit project bundle with metadata and provenance')
    for sub in (stations, read, export):
        sub.add_argument('product', choices=PRODUCTS)
        sub.add_argument('--periods', default='historical,recent', help='comma-separated historical,recent; now for supported subdaily products')
        sub.add_argument('--user-agent', default='meteodock/0.1')
    stations.add_argument('--search', default='', help='filter station IDs or names')
    for sub in (read, export):
        select = sub.add_mutually_exclusive_group(required=True)
        select.add_argument('--stations', help='one or more comma-separated DWD station IDs')
        select.add_argument('--all-stations', action='store_true', help='explicitly request all matching stations; potentially large transfer')
        sub.add_argument('--start', required=True, help='inclusive native date or UTC timestamp')
        sub.add_argument('--end', required=True, help='exclusive native date or UTC timestamp')
        sub.add_argument('--bbox', help='optional geographic bounds west,south,east,north; no buffer')
        sub.add_argument('--variables', help='comma-separated native DWD columns; quality flags are retained')
    export.add_argument('--output', type=Path, required=True, help='new project bundle directory outside the source repository')
    export.add_argument('--include-source-zips', action='store_true', help='also retain the downloaded provider ZIPs, including values outside the selected window')
    args = parser.parse_args(argv)
    try:
        if args.command == 'products':
            print(json.dumps({'products': {key: describe(key) for key in PRODUCTS}}, indent=2))
            return 0
        reader = Observations(args.product, user_agent=args.user_agent,
                              include_source_zips=getattr(args, 'include_source_zips', False))
        if args.command == 'stations':
            rows, _, _ = reader.inventory(args.periods.split(','))
            search = args.search.casefold()
            print(json.dumps({'product': args.product, 'stations': [row for row in rows.values()
                             if search in (row['station_id'] + ' ' + row['name']).casefold()]}, indent=2))
            return 0
        selection = {'start': args.start, 'end': args.end, 'periods': args.periods}
        selection['all_stations' if args.all_stations else 'stations'] = 'true' if args.all_stations else args.stations
        for key in ('bbox', 'variables'):
            if getattr(args, key):
                selection[key] = getattr(args, key)
        if args.command == 'read':
            with reader.query(selection) as result:
                result.write_csv(sys.stdout)
                print(json.dumps(result.metadata), file=sys.stderr)
        else:
            output = args.output.expanduser()
            output.parent.mkdir(parents=True, exist_ok=True)
            manifest = Catalog({args.product: reader}).export(args.product, selection, output)
            print(json.dumps({'manifest': str(manifest)}))
        return 0
    except (OSError, ValueError, RuntimeError, DownloadError, NotAvailable, zipfile.BadZipFile) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
