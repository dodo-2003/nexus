# tiny-support: the smoke-test pack for `make bench`

A tiny benchmark pack in the format `make bench` reads (see `experiments/README.md`): eight
support-ticket labels, 48 rows in `pool.jsonl` (6 per label) and 16 rows in `test.jsonl`
(2 per label).

- **Where it comes from.** The team wrote these short customer messages for this fixture. No
  external dataset was used, so there is no licence to track.
- **What it is for.** Checking that the runner works end to end, on any machine, in seconds
  (`make bench CONFIG=experiments/tiny-mock.yaml`).
- **What it is not.** A benchmark. 16 test rows are far too few to say anything about quality,
  and on the `mock` backend the numbers say nothing about a real model. Never put a number
  from this pack in the thesis or the paper; the real tasks are the packs under `benchmarks/`.
