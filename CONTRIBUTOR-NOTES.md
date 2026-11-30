# IEANTN contribution notes

Personal contributor working notes; not upstream policy and not part of the proposed fingerprint change.

Sources: [PR #292 review](https://github.com/teorth/IEANTN/pull/292#issuecomment-7264692707), [CONTRIBUTING.md](https://github.com/teorth/IEANTN/blob/a03e8ce483bdbf3811fa8980137bcbc1f9db3a73/CONTRIBUTING.md), [architecture](https://github.com/teorth/IEANTN/blob/a03e8ce483bdbf3811fa8980137bcbc1f9db3a73/docs/ARCHITECTURE.md), [roadmap](https://github.com/teorth/IEANTN/blob/a03e8ce483bdbf3811fa8980137bcbc1f9db3a73/docs/ROADMAP.md), [security model](https://github.com/teorth/IEANTN/blob/a03e8ce483bdbf3811fa8980137bcbc1f9db3a73/SECURITY.md).

## Working principles

- Make the cheap path the safe path. Preserve routine contributor workflows.
- Protect the actual authority boundary: reviewed statements, verified edges, and receipt provenance. A local working tree is not authoritative.
- Prefer existing guarantees to parallel mechanisms. Git, Lean, Comparator and CI each have a defined role.
- Bound the human review and maintenance surface. Correctness that is difficult to use carries a real cost.
- Prefer a narrow, recoverable detection mechanism where prevention is disproportionate.
- Begin from a concrete defect; add infrastructure only if its benefits justify its costs in this repository.
- Keep changes local. Do not introduce failure modes in unrelated commands.
- Promote a shared abstraction only when multiple actual uses require it.
- Distinguish evidence, claims, verification, and approval; preserve the repository's existing trust model.
- State residual risks, measurement limits and untested assumptions plainly. Stop when the agreed defect is addressed.

These are a contributor's synthesis, not a quotation or an attribution of universal principles to the maintainer.

## Application: stale fingerprint publication

A long fingerprint computation can outlive a change to its source inputs. Capture a content stamp before computation, compare again before writing any fingerprint files, and refuse with "the tree changed while fingerprinting; rerun" when they differ.

No journal, lock, epoch, directory timestamp/ABA tracking, receipt changes, progress changes, or new contributor workflow. Keep the existing check-only path and output format. Stamp local Lean sources, node metadata, the hash tool, and root build pins/configuration; do not stamp generated fingerprint outputs, solution trees or Lake build caches. A conservative source set is not a complete transitive dependency inventory. Changes restored between observations, and changes after the final observation, remain outside the guarantee.

Regression tests should distinguish persistent relevant edits from unrelated edits, including additions/removals and an unchanged successful path. No hosted CI or physical durability claim follows from this work.

The original transaction protocol remains a separate experiment, not part of this follow-up.
