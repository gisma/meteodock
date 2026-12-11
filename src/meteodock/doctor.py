"""Offline dependency/resource checks for the installed meteorological adapter."""
from importlib.metadata import version
from importlib.resources import files
import json
from pathlib import Path
import shutil
import subprocess


def check(stations=False):
    from eccodes import codes_get_api_version
    import netCDF4
    import numpy
    result={"meteodock":version("meteodock"),"eccodes":codes_get_api_version(),
            "numpy":numpy.__version__,"netCDF4":netCDF4.__version__,
            "station_reader":files("meteodock").joinpath("dwd_stations.R").is_file()}
    if not result["station_reader"]:raise ValueError("Packaged station reader is missing")
    if stations:
        if not shutil.which("Rscript"):raise ValueError("Station collection requires Rscript with sf, data.table and curl")
        expression='stopifnot(all(vapply(c("sf","data.table","curl"),requireNamespace,logical(1),quietly=TRUE)))'
        subprocess.run(["Rscript","--vanilla","-e",expression],check=True,capture_output=True)
        result["station_runtime"]="ready"
    else:result["station_runtime"]="optional; use doctor --stations to verify"
    return result


def init_config(destination):
    payload=files("meteodock").joinpath("resources/config.example.toml").read_bytes()
    destination=Path(destination).expanduser()
    with destination.open("xb") as target:target.write(payload)
    return {"config":str(destination.resolve()),"review_required":True,"collection_started":False}
