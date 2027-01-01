import ast
import json
import random
import re
import sys


def score_ifeval(task, response):
    from langdetect import DetectorFactory
    from instruction_following_eval import evaluation_lib as ev

    random.seed(0)
    DetectorFactory.seed = 0
    example = ev.InputExample(**task)
    responses = {example.prompt: response}
    results = {}
    for mode, check in (("strict", ev.test_instruction_following_strict),
                        ("loose", ev.test_instruction_following_loose)):
        output = check(example, responses)
        results["prompt_" + mode] = [int(output.follow_all_instructions), 1]
        results["instruction_" + mode] = [
            sum(output.follow_instruction_list), len(output.follow_instruction_list)
        ]
    return bool(results["prompt_strict"][0]), results


def score_evalplus(dataset, task, response):
    from evalplus.data.mbpp import mbpp_deserialize_inputs
    from evalplus.eval import PASS, untrusted_check
    from evalplus.eval._special_oracle import MBPP_OUTPUT_NOT_NONE_TASKS
    from evalplus.gen.util import trusted_exec
    from evalplus.sanitize import sanitize

    entry = task["entry_point"]
    prompt = task["prompt"]
    canonical = prompt + task["canonical_solution"]
    # Keep benchmark imports and helpers surrounding the stub, without duplicating the target definition.
    definitions = ast.parse(prompt).body
    helpers = "\n".join(ast.get_source_segment(prompt, node) for node in definitions
                        if not (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == entry))
    blocks = re.findall(r"(?im)^```(?:python3?|py)?[ \t]*\r?\n([\s\S]*?)^```", response)
    candidate = "\n".join(blocks) if blocks else response
    code = sanitize(helpers + "\n" + candidate, entrypoint=entry)
    try:
        readable = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and node.name == entry for node in ast.parse(code).body)
    except (SyntaxError, ValueError):
        readable = False
    passed = {}
    for suite in ("base", "plus"):
        inputs = task[suite + "_input"]
        if dataset == "mbpp":
            inputs = mbpp_deserialize_inputs(task["task_id"], inputs)
        result = False
        if readable:
            outputs, times = trusted_exec(canonical, inputs, entry, record_time=True,
                                          output_not_none=entry in MBPP_OUTPUT_NOT_NONE_TASKS)
            status, _ = untrusted_check(dataset, code, inputs, entry, outputs, task["atol"],
                                        times, fast_check=True)
            result = status == PASS
        passed[suite] = result
    plus = passed["base"] and passed["plus"]
    return plus, {"base_pass_at_1": [int(passed["base"]), 1], "plus_pass_at_1": [int(plus), 1]}, readable


def score_payload(payload):
    name, task, response = payload["name"], payload["task"], payload["response"]
    if isinstance(task, str):
        task = json.loads(task)
    if name == "ifeval":
        correct, metrics = score_ifeval(task, response)
        readable = bool(response.strip())
    else:
        correct, metrics, readable = score_evalplus("mbpp" if name == "mbppplus" else "humaneval", task, response)
    return {"correct": correct, "metrics": metrics, "readable": readable}


if __name__ == "__main__":
    print(json.dumps(score_payload(json.load(sys.stdin))))
