"""Comparison keys derived from recorded settings. Display labels stay on the run."""

import re
from collections import defaultdict
from statistics import median


def Normalise_Label(value):
    return ' '.join((value or '').casefold().split())


def Normalise_Quantisation(value, family):
    label = Normalise_Label(value).lstrip('-').strip()
    prefix = Normalise_Label(family) + '-'
    return label.removeprefix(prefix).lstrip('-') if family else label


def Normalise_Gpu(value, host=''):
    name = Normalise_Label(value)
    if host:
        name = name.removeprefix(Normalise_Label(host) + ' ')
    return re.sub(r'^(?:(?:nvidia|geforce|amd|radeon|intel)\s+)+', '', name)


def Get_GpuKey(run):
    selection = (run.get('settings') or {}).get('gpus') or {}
    if isinstance(selection, dict) and selection.get('uuids') and all(selection['uuids']):
        return tuple(sorted(Normalise_Label(uuid) for uuid in selection['uuids']))
    label = run.get('gpu_mode') or ''
    host = run.get('host_name') or ''
    inventory = (run.get('hardware') or {}).get('gpus') or []
    if not label:
        return ('unknown', str(run.get('id')))
    cards = []
    for part in label.split('+'):
        name = Normalise_Gpu(part, host)
        matches = [gpu for gpu in inventory if name in (Normalise_Gpu(gpu.get('name')), Normalise_Label(gpu.get('uuid')))]
        if len(matches) > 1:
            # An old name-only record cannot identify which identical card ran.
            return ('unknown', str(run.get('id')))
        uuid = matches[0].get('uuid') if matches else None
        cards.append(Normalise_Label(uuid) or name)
    if len(set(cards)) != len(cards):
        return ('unknown', str(run.get('id')))
    return tuple(sorted(cards))


def Get_MachineKey(run):
    return run.get('host_id') or run.get('host_name') or run.get('id')


def Get_EngineKey(run):
    return Normalise_Label(run.get('engine')), Normalise_Label(run.get('engine_version'))


def Get_LoadKey(run):
    group = run.get('concurrent_group') or ''
    return run.get('concurrent_models') or 1, group


def Get_SetupKey(run):
    return (Get_MachineKey(run), Get_GpuKey(run), Normalise_Label(run.get('family')),
            Normalise_Quantisation(run.get('quantisation'), run.get('family')),
            Get_EngineKey(run), run.get('context'), Get_LoadKey(run))


def Get_Speculation(run):
    return next((t.split(':', 1)[1] for tag in run.get('tags') or []
                 if (t := Normalise_Label(tag)).startswith('speculation:')), None)


def Is_OperationalTag(tag):
    if Normalise_Label(tag).startswith(('thinking:', 'effort:')):
        return True
    return bool(re.search(r'(^|[\W_])(speculation|audit|smoke|control|baseline|ladder|pilot|probe|retest|retry|screen|finalist|placement)([\W_]|$)',
                          tag, re.IGNORECASE))


def Get_SpeedProtocol(run):
    settings = run.get('settings') or {}
    return (settings.get('test') or 'speed', settings.get('prompt_tokens_target'), settings.get('output_tokens'),
            settings.get('timing'), Get_Speculation(run))


def Is_ShortSpeed(run):
    settings = run.get('settings') or {}
    test = settings.get('test')
    return test == 'speed.short' or (test in (None, 'speed') and settings.get('output_tokens') != 128)


def Group_SpeedRuns(rows):
    groups = defaultdict(list)
    for row in rows:
        if row['successful_samples'] >= 2 and row['tps'] is not None:
            groups[Get_SetupKey(row), Get_SpeedProtocol(row)].append(row)
    return groups


def Get_TypicalRun(rows):
    tps = median(row['tps'] for row in rows)
    return min(reversed(rows), key=lambda row: abs(row['tps'] - tps))
