# Known limits

An honest list of what is not done or not verified yet.

## Not verified on real hardware by this project

- The agent on Apple Silicon Macs, and on Windows or Linux ARM64 beyond what is listed in [agent](agent.md). The Apple Silicon sensor parser is tested only against text I wrote from the documented format, not against a real Apple Silicon Mac.
- Power control has been run for real once, on one plug and one machine, with a supervised network outage as the trigger. Other plugs, firmware and failure modes (a genuine kernel hang) are not covered.
- Telemetry beyond `nvidia-smi` on macOS and Windows (no CPU power there), and AMD or Intel GPUs.
- Local runs record the agent machine as the host. Run the agent on the inference machine when measuring hardware speed.

## Not built

- Service installers for macOS and Windows; code signing for their binaries.
- SNMP and IPMI collectors (the design allows them).
- More than one server process (the scheduler and agent registry are per process).
- A GitHub wiki: the `docs/` folder is the documentation, and `scripts/Sync-Wiki.sh` copies it to the wiki when one exists.
- Single sign-on (OIDC or SAML), multi-factor sign-in and email password resets for accounts. Local accounts with roles are built.

## Behaviour to be aware of

- Imported speed results are legacy. Their time to first token can be an estimate from engine prompt evaluation time (`prompt_ms`), flagged in the sample.
- Memory buckets on the trade-off chart come from recorded VRAM; results without it fall under unknown.
- Quality results cover the generated sets that were run. The catalogue has no general-knowledge test.
