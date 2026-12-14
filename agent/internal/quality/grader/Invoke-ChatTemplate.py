# Renders a conversation with a model's official chat template the way Hugging Face transformers does: a sandboxed Jinja environment with
# trim_blocks, lstrip_blocks, loop controls, its tojson filter, raise_exception and strftime_now. Reads {template, bos, eos, now, messages}
# as JSON on stdin and prints {prompt} or {error, rejected}. rejected means the template itself refused the conversation.
import json
import re
import sys
from datetime import datetime

from jinja2 import nodes
from jinja2.ext import Extension, loopcontrols
from jinja2.sandbox import ImmutableSandboxedEnvironment


class Rejected(Exception):
    pass


class Generation(Extension):
    tags = {"generation"}

    def parse(self, parser):
        lineno = next(parser.stream).lineno
        body = parser.parse_statements(("name:endgeneration",), drop_needle=True)
        return nodes.CallBlock(self.call_method("render_generation"), [], [], body).set_lineno(lineno)

    def render_generation(self, caller):
        # Transformers uses this block to track assistant token spans. Only the prompt text is needed here.
        return caller()


def raise_exception(message):
    raise Rejected(message)


def tojson(value, ensure_ascii=False, indent=None, separators=None, sort_keys=False):
    return json.dumps(value, ensure_ascii=ensure_ascii, indent=indent, separators=separators, sort_keys=sort_keys)


data = json.load(sys.stdin)
now = datetime.fromisoformat(data.get('now', '2026-01-02T00:00:00+00:00'))
env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols, Generation])
env.filters['tojson'] = tojson
env.globals['raise_exception'] = raise_exception


def render(template, clock, date_string=None):
    kwargs = dict(data.get('chat_template_kwargs', {}))
    if date_string is not None:
        kwargs.setdefault('date_string', date_string)
    kwargs.setdefault('strftime_now', clock.strftime)
    return template.render(messages=data['messages'], add_generation_prompt=True,
                           bos_token=data['bos'], eos_token=data['eos'], **kwargs)


def trim(prompt):
    return prompt.removeprefix(data['bos']).removesuffix(data['eos'])


def matches_engine_date(template, actual):
    # Replay the reference with a real date from the engine. Every other byte must still match.
    for pattern, fmt in ((r'\b\d{4}-\d{2}-\d{2}\b', '%Y-%m-%d'),
                         (r'\b\d{1,2} [A-Z][a-z]{2} \d{4}\b', '%d %b %Y')):
        for value in dict.fromkeys(re.findall(pattern, actual)):
            try:
                clock = datetime.strptime(value, fmt)
            except ValueError:
                continue
            if trim(render(template, clock)) == actual:
                return True
            # Some llama.cpp templates use its date_string variable instead of calling strftime_now.
            if 'date_string' in data['template'] and trim(render(template, clock, clock.strftime('%d %b %Y'))) == actual:
                return True
    return False


try:
    template = env.from_string(data['template'])
    prompt = render(template, now)
    out = {'prompt': prompt}
    if 'engine_prompt' in data and ('strftime_now' in data['template'] or 'date_string' in data['template']):
        actual = trim(data['engine_prompt'])
        if trim(prompt) != actual and matches_engine_date(template, actual):
            out['date_matched'] = True
except Rejected as e:
    out = {'error': str(e), 'rejected': True}
except Exception as e:
    out = {'error': f'{type(e).__name__}: {e}'}
print(json.dumps(out))
