"""Test types a plan can contain. The agent reports which of these it can run; the UI offers them for drag-to-order plans."""
MMLUPRO_SAMPLE_TITLE = 'MMLU-Pro (10% sample, 1,203 of 12,032 questions; scores within about 3 points of the full set)'
MMLUPRO_FULL_TITLE = 'MMLU-Pro (full set, 12,032 questions)'
MMLUPRO_FULL_SIZE = 12032

PUBLIC_SETS = {
    'mmlupro': (MMLUPRO_SAMPLE_TITLE, 1203, 2400, 4000, False),
    'gpqa': ('GPQA Diamond', 198, 400, 4096, False),
    'ifeval': ('IFEval', 541, 220, 4096, True),
    'humanevalplus': ('HumanEval+', 164, 350, 4096, True),
    'mbppplus': ('MBPP+', 378, 300, 4096, True),
    'bfcl': ('BFCL non-live', 1390, 1100, 4096, True),
}
PUBLIC_SET_LABEL = "Public set: the questions are published, so they may be in a model's training data. Compare with published scores that state the same method."

CATALOG = [
    {'id': 'speed.short', 'group': 'Speed', 'title': 'Short-prompt speed', 'needs': ['endpoint'],
     'description': 'Prompt processing and generation speed on a short prompt, with a warm-up. Every sample generates exactly the tokens asked for.',
     'params': {'prompt_tokens': 256, 'output_tokens': 256, 'warmup': 1, 'runs': 3}},
    {'id': 'speed.context', 'group': 'Speed', 'title': 'Context ladder', 'needs': ['endpoint'],
     'description': 'Speed and time to first token at increasing actual prompt lengths, with a fixed output length.',
     'params': {'prompt_tokens': [2000, 8000, 16000, 32000], 'output_tokens': 128, 'warmup': 1, 'runs': 1}},
    {'id': 'load.concurrency', 'group': 'Load', 'title': 'Concurrency sweep', 'needs': ['endpoint'],
     'description': 'Fixed number of simultaneous requests; reports per-user and total throughput.',
     'params': {'concurrency': [1, 2, 4], 'requests': 10, 'prompt_tokens': 550, 'output_tokens': 128, 'warmup': 1}},
    {'id': 'load.coldstart', 'group': 'Load', 'title': 'Cold start', 'needs': ['endpoint', 'engine_control'],
     'description': 'Restart the engine, then time the first request after it reports ready.',
     'params': {'repeats': 3, 'prompt_tokens': 256, 'output_tokens': 64}},
    {'id': 'quality.tools', 'group': 'Quality', 'title': 'Tool calling', 'needs': ['endpoint'],
     'description': 'Generated requests that need one tool call, two calls or none, graded by an exact match of the calls and their arguments.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'quality.instructions', 'group': 'Quality', 'title': 'Instruction following', 'needs': ['endpoint'],
     'description': 'Generated writing tasks with checkable constraints (bullet points, paragraphs, words, formats); every constraint is checked in code.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'quality.coding', 'group': 'Quality', 'title': 'Coding', 'needs': ['endpoint', 'docker'],
     'description': 'Generated Python functions from a written specification, graded by hidden tests in an offline container.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'quality.reasoning', 'group': 'Quality', 'title': 'Reasoning', 'needs': ['endpoint'],
     'description': 'Generated word problems and logic puzzles with exactly one right answer.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'quality.longcontext', 'group': 'Quality', 'title': 'Long context', 'needs': ['endpoint'],
     'description': 'Questions that combine facts from invented documents of about 7,000 words; needs 15,360 tokens of context with thinking off or 24,576 with thinking on.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'quality.needle', 'group': 'Quality', 'title': 'Long-context needle', 'needs': ['endpoint'],
     'description': 'Retrieve exact codes hidden at different depths in generated prompts of about 32,000 tokens. Needs 40,960 tokens of context with thinking off or 49,152 with thinking on.',
     'params': {'size': 100, 'thinking': 'off'}},
    {'id': 'speed.multi', 'group': 'Speed', 'title': 'Several models at once', 'needs': ['endpoint'],
     'description': 'Runs the short-prompt speed test on several engine/model targets at the same time and records that the results were measured under shared load, so they are not comparable with solo runs.',
     'params': {'targets': [], 'prompt_tokens': 256}},
] + [
    {'id': f'quality.{name}', 'group': 'Public benchmarks', 'title': title,
     'needs': ['endpoint', 'docker'] if docker else ['endpoint'],
     'description': ('Fixed seeded draw across all 14 categories. Set sample to "full" for the entire set.'
                     if name == 'mmlupro' else f'Full pinned set of {size:,} questions for finalist models.'),
     'params': {'thinking': 'off', 'sample': '10%'} if name == 'mmlupro' else {'thinking': 'off'}}
    for name, (title, size, _, _, docker) in PUBLIC_SETS.items()
]
BY_ID = {t['id']: t for t in CATALOG}

QUALITY_SETS = [t['id'].removeprefix('quality.') for t in CATALOG if t['group'] == 'Quality']
STANDINGS_SETS = [*QUALITY_SETS, *PUBLIC_SETS]


def _Gpu_List(v):
    return v is None or (isinstance(v, list) and all(isinstance(u, str) and u.strip() for u in v) and len(set(v)) == len(v))


def Get_QualitySize(test, params):
    if test == 'quality.mmlupro' and params.get('sample') == 'full':
        return MMLUPRO_FULL_SIZE, MMLUPRO_FULL_SIZE
    public = PUBLIC_SETS.get(test.removeprefix('quality.'))
    return (public[1], public[1]) if public else (100, 500)


def _Quality_Problem(test, params):
    if test == 'quality.mmlupro' and params.get('sample', '10%') not in ('10%', 'full'):
        return 'sample must be "10%" or "full"'
    default_size, maximum = Get_QualitySize(test, params)
    size = params.get('size', default_size)
    if type(size) is not int or not 1 <= size <= maximum or params.get('thinking', 'off') not in ('off', 'on'):
        return f'size must be 1 to {maximum} questions and thinking "off" or "on"'
    return None


def Test_Plan(steps, template=False):
    """Return a list of problems with a plan's steps (empty when valid). A template may leave machine-specific targets to be chosen later."""
    problems = []
    if not isinstance(steps, list) or not steps:
        return ['a plan needs at least one step']
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or step.get('test') not in BY_ID:
            problems.append(f"step {i + 1}: unknown test {step.get('test') if isinstance(step, dict) else step!r}")
        elif not isinstance(step.get('params', {}), dict):
            problems.append(f'step {i + 1}: params must be an object')
        elif not _Gpu_List(step.get('params', {}).get('gpus')):
            problems.append(f'step {i + 1}: gpus must be a list of GPU UUIDs')
        elif step['test'].startswith('quality.'):
            if problem := _Quality_Problem(step['test'], step.get('params', {})):
                problems.append(f'step {i + 1}: {problem}')
        elif step['test'] == 'speed.multi' and not (template and 'targets' not in step.get('params', {})):
            targets = step.get('params', {}).get('targets')
            if not isinstance(targets, list) or len(targets) < 2:
                problems.append(f'step {i + 1}: several models at once requires at least two targets')
            elif any(not isinstance(t, dict) or not isinstance(t.get('engine'), str) or not t['engine'].strip() for t in targets):
                problems.append(f'step {i + 1}: each target needs an engine name')
    return problems
