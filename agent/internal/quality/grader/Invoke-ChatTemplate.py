# Renders a conversation with a model's official chat template the way Hugging Face transformers does: a sandboxed Jinja environment with
# trim_blocks, lstrip_blocks, loop controls, its tojson filter, raise_exception and strftime_now. Reads {template, bos, eos, now, messages}
# as JSON on stdin and prints {prompt} or {error, rejected}. rejected means the template itself refused the conversation.
import json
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
# The agent's local time, so dated templates match an engine on the same host rather than the container's UTC clock.
now = datetime.fromisoformat(data['now'])
env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols, Generation])
env.filters['tojson'] = tojson
env.globals['raise_exception'] = raise_exception
env.globals['strftime_now'] = now.strftime
try:
    prompt = env.from_string(data['template']).render(messages=data['messages'], add_generation_prompt=True,
                                                      bos_token=data['bos'], eos_token=data['eos'],
                                                      **data.get('chat_template_kwargs', {}))
    out = {'prompt': prompt}
except Rejected as e:
    out = {'error': str(e), 'rejected': True}
except Exception as e:
    out = {'error': f'{type(e).__name__}: {e}'}
print(json.dumps(out))
