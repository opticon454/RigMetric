import ast
import copy
import json
import re
import sys
import types
from pathlib import Path

from bfcl_eval.constants.enums import Language, ModelStyle
from bfcl_eval.constants.type_mappings import GORILLA_TO_OPENAPI

# The checker reads this flag from the full model registry. The OpenAI native
# format always flattens dotted tool names and needs no provider SDKs.
config = types.ModuleType("bfcl_eval.constants.model_config")
config.MODEL_CONFIG_MAPPING = {"rigmetric": types.SimpleNamespace(underscore_to_dot=True)}
sys.modules[config.__name__] = config
from bfcl_eval.eval_checker.ast_eval.ast_checker import ast_checker


def upstream_functions(path, names):
    # Load the relevant definitions without importing API providers.
    source = Path("/opt/benchmarks/bfcl_eval", path).read_text()
    tree = ast.parse(source)
    defs = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in defs} != set(names):
        raise RuntimeError("BFCL helper definitions are missing")
    exec(compile(ast.Module(body=defs, type_ignores=[]), path, "exec"), globals())


def prepare(rows):
    upstream_functions("model_handler/utils.py", ("_cast_to_openai_type", "convert_to_tool"))
    upstream_functions("utils.py", ("is_java", "is_js", "_get_language_specific_hint",
                                    "_func_doc_language_specific_pre_processing"))
    questions = []
    for row in rows:
        functions = _func_doc_language_specific_pre_processing(copy.deepcopy(row["function"]), row["category"])
        tools = convert_to_tool(functions, GORILLA_TO_OPENAPI, ModelStyle.OPENAI_COMPLETIONS)
        questions.append({"prompt": row["question"][0][0]["content"], "tools": tools})
    return questions


def score(task, calls):
    category = task["category"]
    try:
        decoded = [{call["name"]: json.loads(call["arguments"])} for call in calls]
        valid = all(isinstance(next(iter(call.values())), dict) for call in decoded)
    except (TypeError, ValueError):
        decoded, valid = [], False
    if category == "irrelevance":
        correct = valid and not decoded
    elif not valid or not decoded:
        correct = False
    else:
        language = {"simple_java": Language.JAVA,
                    "simple_javascript": Language.JAVASCRIPT}.get(category, Language.PYTHON)
        correct = ast_checker(task["function"], decoded, task["ground_truth"],
                              language, category, "rigmetric")["valid"]
    readable = valid and (bool(decoded) or category == "irrelevance")
    return {"correct": correct, "metrics": {category: [int(correct), 1]}, "readable": readable}


payload = json.load(sys.stdin)
if "rows" in payload:
    print(json.dumps(prepare(payload["rows"])))
else:
    print(json.dumps(score(payload["task"], payload["calls"] or [])))
