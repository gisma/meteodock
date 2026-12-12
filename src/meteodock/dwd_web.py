"""Local source selection over MeteoDock's existing data and export interfaces."""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
import re
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from threading import RLock
from urllib.parse import urlsplit
import zipfile

from .catalog import Catalog
from .dwd import Observations, PRODUCTS, describe
from .feed import DownloadError, NotAvailable
from .gui_sources import SOURCES, ARCHIVE_PRODUCTS, archive_path, inspect_archive, export_archive, command


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, project_root=None, archive=None):
        self.project_root = Path(project_root).expanduser().resolve() if project_root else None
        if self.project_root and self.project_root.is_relative_to(Path(__file__).resolve().parents[2]):
            raise ValueError('project snapshots must be stored outside the code repository')
        self.archive = Path(archive).expanduser() if archive else None
        self.archive_lock = RLock()  # Serialize this GUI's native NetCDF/HDF5 calls.
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def local_request(self):
        return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}',
                                           f'localhost:{self.server.server_port}'}

    def send(self, code, payload, kind='application/json', filename=None):
        data = json.dumps(payload).encode() if kind == 'application/json' else payload
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, kind, filename):
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(path.stat().st_size))
        self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        with path.open('rb') as stream:
            copyfileobj(stream, self.wfile, length=1024 * 1024)

    def do_GET(self):
        if not self.local_request():
            self.send(403, {'error': 'Use the local GUI address'})
            return
        if self.path == '/':
            self.send(200, files('meteodock').joinpath('resources/dwd.html').read_bytes(), 'text/html; charset=utf-8')
        elif self.path == '/gui.js':
            self.send(200, files('meteodock').joinpath('resources/gui.js').read_bytes(), 'text/javascript; charset=utf-8')
        elif self.path == '/api/products':
            self.send(200, {'products': {key: describe(key) for key in PRODUCTS}, 'sources': SOURCES,
                            'default_archive': str(self.server.archive) if self.server.archive else '',
                            'project_archiving_available': self.server.project_root is not None})
        else:
            self.send(404, {'error': 'Unknown endpoint'})

    def output(self, body, temporary_root):
        project = body.get('project', '')
        if not project:
            return temporary_root / 'bundle'
        if not self.server.project_root:
            raise ValueError('Project archiving was not configured at server startup')
        if not isinstance(project, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', project):
            raise ValueError('Project name must use letters, numbers, underscores or hyphens')
        parent = self.server.project_root / project
        parent.mkdir(parents=True, exist_ok=True)
        token = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        return parent / (body['product'] + '-' + token)

    def export(self, body, output):
        product = body['product']
        if product in PRODUCTS:
            return Catalog({product: Observations(product)}).export(product, body['selection'], output)
        with self.server.archive_lock:
            return export_archive(body, self.server.archive, output)

    def do_POST(self):
        origin = self.headers.get('Origin')
        if not self.local_request() or self.headers.get_content_type() != 'application/json' or (origin and urlsplit(origin).netloc != self.headers.get('Host')):
            self.send(403, {'error': 'Use same-origin JSON requests'})
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 < length <= 32768:
                raise ValueError('Invalid request length')
            body = json.loads(self.rfile.read(length))
            allowed = {'product', 'selection', 'project', 'archive', 'collect_missing', 'bbox', 'output', 'action'}
            if not isinstance(body, dict) or set(body) - allowed:
                raise ValueError('Invalid request fields')
            selection = body.get('selection', {})
            if not isinstance(selection, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in selection.items()):
                raise ValueError('Selection fields must be strings')
            if type(body.get('collect_missing', False)) is not bool:
                raise ValueError('The missing-input switch must be true or false')
            if self.path == '/api/command':
                self.send(200, command(body, self.server.archive))
                return
            if self.path == '/api/archive':
                with self.server.archive_lock:
                    result = inspect_archive(archive_path(body, self.server.archive))
                self.send(200, result)
                return
            product = body.get('product')
            if product not in PRODUCTS and product not in ARCHIVE_PRODUCTS:
                raise ValueError('This source has no implemented MeteoDock connector')
            if self.path == '/api/stations':
                rows, _, _ = Observations(product).inventory(selection.get('periods', 'historical,recent').split(','))
                self.send(200, {'stations': list(rows.values())})
            elif self.path == '/api/preview' and product in PRODUCTS:
                with Observations(product).query(selection) as result:
                    self.send(200, {'columns': result.columns, 'rows': list(result.rows(limit=100)), 'metadata': result.metadata,
                                    'preview_limit': 100})
            elif self.path in ('/api/preview', '/api/csv', '/api/bundle'):
                with TemporaryDirectory(prefix='meteodock-download-') as tmp:
                    root = Path(tmp)
                    if self.path == '/api/csv':
                        if product not in PRODUCTS:
                            raise ValueError('Use the native project bundle for this source')
                        with Observations(product).query(selection) as result:
                            path = root / 'observations.csv'
                            result.write_csv(path)
                        self.send_file(path, 'text/csv; charset=utf-8', 'dwd-observations.csv')
                    else:
                        output = self.output(body, root) if self.path == '/api/bundle' else root / 'bundle'
                        manifest = self.export(body, output)
                        if self.path == '/api/preview':
                            metadata = json.loads(manifest.read_text())
                            self.send(200, {'columns': ['role', 'path', 'bytes', 'sha256'],
                                            'rows': [{'role': role, **record} for role, record in metadata['files'].items()],
                                            'metadata': metadata, 'data_kind': 'bundle'})
                        else:
                            name = 'dwd-project-bundle' if product in PRODUCTS else 'meteodock-bundle'
                            archive = root / (name + '.zip')
                            with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as target:
                                for path in output.iterdir():
                                    target.write(path, name + '/' + path.name)
                            self.send_file(archive, 'application/zip', archive.name)
            else:
                self.send(404, {'error': 'Unknown endpoint'})
        except (OSError, ValueError, TypeError, RuntimeError, DownloadError, NotAvailable, zipfile.BadZipFile) as exc:
            self.send(400, {'error': str(exc)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, prog='meteodock gui')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--archive', type=Path, help='existing MeteoDock archive for ICON, radar and collected station windows')
    parser.add_argument('--project-root', type=Path, help='external project-snapshot directory; omitted means downloads only')
    args = parser.parse_args(argv)
    with Server(('127.0.0.1', args.port), args.project_root, args.archive) as server:
        print(f'MeteoDock: http://127.0.0.1:{server.server_port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
