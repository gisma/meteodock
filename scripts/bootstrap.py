"""Install MeteoDock into an explicit Python environment without starting services."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys
import venv

SOURCE = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=SOURCE/".venv")
    parser.add_argument("--editable", action="store_true", help="Use editable local sources for development")
    parser.add_argument("--system-site-packages", action="store_true", help="Expose installed system GIS/Python dependencies")
    parser.add_argument("--wheelhouse", type=Path, help="Directory containing local dependency wheels")
    parser.add_argument("--offline", action="store_true", help="Use only supplied local artifacts")
    parser.add_argument("--no-build-isolation", action="store_true", help="Use an already installed local build backend")
    parser.add_argument("--plan", action="store_true", help="Print the install command without writing files")

    args = parser.parse_args(argv)
    if sys.version_info < (3,10) or not sys.platform.startswith("linux"):
        parser.error("Linux and Python >= 3.10 are required")
    destination=args.venv.expanduser().resolve()
    sources=[SOURCE]
    command=[str(destination/"bin/python"),"-m","pip","install"]
    if args.offline:command.append("--no-index")
    if args.wheelhouse:command.extend(["--find-links",str(args.wheelhouse.expanduser().resolve())])
    if args.no_build_isolation:command.append("--no-build-isolation")
    for source in sources:
        if source is None:continue
        source=source.expanduser().resolve()
        if not source.exists():parser.error("Source or wheel does not exist: "+str(source))
        if args.editable and source.is_dir():command.append("--editable")
        command.append(str(source))
    print(shlex.join(command),flush=True)
    if args.plan:return 0
    if destination.exists() and not (destination/"pyvenv.cfg").is_file():
        parser.error("Refusing a non-venv destination: "+str(destination))
    if not destination.exists():
        venv.EnvBuilder(with_pip=True,system_site_packages=args.system_site_packages).create(destination)
    elif args.system_site_packages and 'include-system-site-packages = true' not in (destination/'pyvenv.cfg').read_text():
        parser.error("Existing environment does not expose system site packages; choose a fresh destination")
    subprocess.run(command,check=True)
    environment=dict(os.environ)
    environment.pop("HYMOSIM_APPLICATION",None)
    subprocess.run([str(destination/"bin/python"),"-I","-B","-m","meteodock","doctor"],
                   cwd=destination,env=environment,check=True)
    print("Installed MeteoDock. Services, collection and model jobs were not started.")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
