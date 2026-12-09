# The agent runs this image offline and without capabilities (see DockerGrader).
FROM python:3.13-slim-trixie
RUN pip install --no-cache-dir --no-deps evalplus==0.3.1 \
    && pip install --no-cache-dir numpy==2.3.4 psutil==7.2.1 appdirs==1.4.4 wget==3.2 tempdir==0.7.1 \
        tree-sitter==0.25.2 tree-sitter-python==0.25.0 datasets==4.4.2 termcolor==3.2.0 tqdm==4.67.1 \
        absl-py==2.3.1 langdetect==1.0.9 immutabledict==4.2.2 nltk==3.9.2 jinja2==3.1.6
ENV PYTHONPATH=/opt/benchmarks NLTK_DATA=/opt/nltk_data
ADD https://raw.githubusercontent.com/google-research/google-research/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/evaluation_lib.py /opt/benchmarks/instruction_following_eval/evaluation_lib.py
ADD https://raw.githubusercontent.com/google-research/google-research/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/instructions.py /opt/benchmarks/instruction_following_eval/instructions.py
ADD https://raw.githubusercontent.com/google-research/google-research/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/instructions_registry.py /opt/benchmarks/instruction_following_eval/instructions_registry.py
ADD https://raw.githubusercontent.com/google-research/google-research/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/instructions_util.py /opt/benchmarks/instruction_following_eval/instructions_util.py
ADD https://raw.githubusercontent.com/nltk/nltk_data/550b6625bcef1f2abff2ff770a5a0d272c9c6b2a/packages/tokenizers/punkt_tab.zip /opt/punkt_tab.zip
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/constants/enums.py /opt/benchmarks/bfcl_eval/constants/enums.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/constants/type_mappings.py /opt/benchmarks/bfcl_eval/constants/type_mappings.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/eval_checker/ast_eval/ast_checker.py /opt/benchmarks/bfcl_eval/eval_checker/ast_eval/ast_checker.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/eval_checker/ast_eval/type_convertor/java_type_converter.py /opt/benchmarks/bfcl_eval/eval_checker/ast_eval/type_convertor/java_type_converter.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/eval_checker/ast_eval/type_convertor/js_type_converter.py /opt/benchmarks/bfcl_eval/eval_checker/ast_eval/type_convertor/js_type_converter.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/model_handler/utils.py /opt/benchmarks/bfcl_eval/model_handler/utils.py
ADD https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/utils.py /opt/benchmarks/bfcl_eval/utils.py
RUN python -m zipfile -e /opt/punkt_tab.zip /opt/nltk_data/tokenizers \
    && chmod -R a+rX /opt/benchmarks /opt/nltk_data
WORKDIR /tmp
