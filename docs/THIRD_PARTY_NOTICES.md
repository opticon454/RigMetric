# Third-party notices

## homelab-monitor discovery

The agent adapts the independent evidence merge, bounded concurrent probing and model-list shape validation ideas from [homelab-monitor](https://github.com/SikamikanikoBG/homelab-monitor/tree/b6eda4e74377ee18e54ef4fbc1c126eb36fb9f41), pinned at `b6eda4e74377ee18e54ef4fbc1c126eb36fb9f41`. The implementation is in `agent/internal/discovery/engines.go` and `endpoints.go`.

```text
MIT License

Copyright (c) 2026 Arsen Apostolov

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```


## Public benchmark data and scoring

Dataset caches and the scoring image are populated from the original sources at the revisions listed in [quality tests](quality-tests.md#public-benchmarks).

- MMLU-Pro data is MIT. The adapted evaluation routines are Apache 2.0. [Dataset licence](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/blob/b189ec765aa7ed75c8acfea42df31fdae71f97be/README.md) and [evaluation code licence](https://github.com/TIGER-AI-Lab/MMLU-Pro/blob/f418b116db00b065c2aea046518d8fcf74d39872/LICENSE).
- GPQA Diamond data is Creative Commons Attribution 4.0. The adapted GPQA baseline is MIT, copyright 2022 I. David Rein. [Dataset licence](https://huggingface.co/datasets/Idavidrein/gpqa/blob/83022cefff930aea54f654c0b282e74b9eeda5c6/license.txt) and [baseline code licence](https://github.com/idavidrein/gpqa/blob/56686c06f5e19865c153de0fdb11be3890014df7/LICENSE).
- IFEval data and Google Research instruction checkers are Apache 2.0. [Dataset licence](https://huggingface.co/datasets/google/IFEval/blob/966cd89545d6b6acfd7638bc708b98261ca58e84/README.md) and [checker code licence](https://github.com/google-research/google-research/blob/e6890f85757dd84e27ca6df2dd30651dafad28e0/LICENSE).
- EvalPlus, HumanEval+ and MBPP+ releases are Apache 2.0. EvalPlus also uses code derived from OpenAI HumanEval under the MIT licence, which its scorer credits in the source. [EvalPlus licence](https://github.com/evalplus/evalplus/blob/v0.3.1/LICENSE), [HumanEval+ licence](https://github.com/evalplus/humanevalplus_release/blob/main/LICENSE), [MBPP+ licence](https://github.com/evalplus/mbppplus_release/blob/main/LICENSE) and [HumanEval licence](https://github.com/openai/human-eval/blob/master/LICENSE).
- BFCL v4 data and Gorilla AST checking code are Apache 2.0. [Dataset licence](https://github.com/ShishirPatil/gorilla/blob/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data/README.md) and [checker code licence](https://github.com/ShishirPatil/gorilla/blob/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/LICENSE).

The adapted GPQA baseline uses the following licence.

```text
MIT License

Copyright (c) 2022 I. David Rein

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
