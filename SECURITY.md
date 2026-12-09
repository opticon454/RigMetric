# Security policy

## Supported versions

Only the [latest release](https://github.com/opticon454/RigMetric/releases/latest) receives security fixes. Upgrade before reporting a problem, in case it is already fixed.

## Reporting a vulnerability

Report vulnerabilities privately through [GitHub's private vulnerability reporting](https://github.com/opticon454/RigMetric/security/advisories/new). Do not open a public issue, pull request or discussion for a security problem.

Include:

- the version (the server image tag, or the output of `rigmetric-agent version`) and how it is deployed
- the steps to reproduce the problem, and what an attacker gains
- any logs or proof of concept, with secrets and private addresses removed

RigMetric is maintained by one person, so responses are best effort. You will get an answer in the advisory, and a fix is published as a new release with the advisory once it is ready. Please give a reasonable time for a fix before disclosing the problem publicly.

## Scope

In scope: the server, the agent, the web interface, the Docker images and the release workflow in this repository.

Out of scope: the inference engines and models RigMetric benchmarks, and deployments that ignore the guidance in [Security](docs/security.md), such as running an open-access server where untrusted people can reach it.
