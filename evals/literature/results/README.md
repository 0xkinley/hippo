# Archived literature evaluation receipts

The full 29 November 2026 result payloads are stored outside the checkout in `../hippo-hsre-results-2026-11-29` on the original workstation. [SHA256SUMS](SHA256SUMS) records the original filenames and byte-for-byte hashes. Frozen questions, reference labels, and candidate policies remain under [the literature evaluation directory](../README.md).

Verify the external copy from its directory with `shasum -a 256 -c SHA256SUMS`. The same receipts can be recovered from the historical commit in a clone that contains it.

```sh
hsre_archive="$(mktemp -d)"
git archive d595434 evals/literature/results | tar -x -C "$hsre_archive"
(
  cd "$hsre_archive/evals/literature/results" &&
  shasum -a 256 -c /path/to/current/checkout/evals/literature/results/SHA256SUMS
)
```

Use the external receipts for [ranking and latency replay](../../../docs/reviews/hsre-candidate-stabilization.md#engineering-replay). The regular offline test suites use the small checked-in fixtures.
