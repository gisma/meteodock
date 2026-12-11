"""Prepare collector units from installed paths without enabling or starting them."""
from pathlib import Path
import sys


def _quote(value):
    value=str(value)
    if any(c in value for c in '\n\r\0'):
        raise ValueError('Service paths must not contain control characters')
    value=value.replace('%','%%').replace('\\','\\\\').replace('"','\\"').replace('$','$$')
    return '"'+value+'"'


def prepare(config, directory):
    config=Path(config).expanduser().resolve()
    if not config.is_file():raise ValueError('Create and review a collector configuration first')
    directory=Path(directory).expanduser()
    command=' '.join(_quote(v) for v in (sys.executable,'-B','-m','meteodock','-c',config,'run'))
    working=str(config.parent).replace('%','%%')
    units={
        'meteodock.service': '[Unit]\nDescription=MeteoDock weather collection\n\n[Service]\nType=oneshot\nWorkingDirectory='+working+'\nExecStart='+command+'\nUMask=0077\n',
        'meteodock.timer': '[Unit]\nDescription=Hourly MeteoDock weather collection\n\n[Timer]\nOnCalendar=*-*-* *:20:00\nPersistent=true\nUnit=meteodock.service\n\n[Install]\nWantedBy=timers.target\n'}
    for name in units:
        p=directory/name
        if p.exists() or p.is_symlink():raise FileExistsError('Refusing to overwrite existing unit: '+str(p))
    directory.mkdir(parents=True,exist_ok=True)
    for name,text in units.items():
        with (directory/name).open('x') as target:target.write(text)
    return {'units':[str((directory/name).resolve()) for name in units],
            'enabled':False,'collection_started':False}
