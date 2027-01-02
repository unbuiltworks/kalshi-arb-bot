# Private return of the signed successor 9ad31991 (ciphertext only)

`return_9ad31991.tar.age.b64` is base64 text of an `age` ciphertext encrypted ONLY to the owner's review
recipient `age1g2mrcmzh75y8kv6usv88sd6t9uw4z9z776w6spqspapfazm8n43qdc8739` (#251 comment 8289042047).
Nobody else, this session included, can decrypt it. Decode the base64, then `age -d`.

| item | SHA-256 |
|---|---|
| ciphertext (after base64 decoding) | 07f67e15ec660108a754f6417ed9d18e9140eb80341257416e1665b2edd27f3e |
| plaintext tar | d6ae7352eefe2bf8345c5de70335d7b0da54467b51857d2c08aa27baea9ad1a1 |
| git bundle inside (`l5-btc5m-mo-money-successor-9ad31991.bundle`, branch tip not `1dbe8228`) | 0ae4709a9ee532578f583842893e9a7420372176a390d07d5e02a06bd8a38080 |

Inside: the bundle of the four signed commits `e402b494` -> `cde7fc8f` -> `038804db` -> `9ad31991c720690471481ae55e184a45f7566e0b`
(parent `1dbe822856da7f92b49d0ac456d97b9a36beedb3`), the successor report, the Option B memo (offline
development and testing only), the independent reviewer checklist, draft approval material (not an approval;
no windows proposed), the (expired, never approved or armed) rehearsal package pinned to the successor with the
positive run and every negative control, the semantics-field negative-control results, regression logs and
failure-id deltas against the `038804db` baseline, supplement check outputs, all build and review reports,
signature verification output, the #260 inventory and harness design, the dyn_tick shadow assessment, and a
`SHA256SUMS` over all of them. No credentials, identities, account data or order documents. Engineering only;
nothing deployed, armed or sent.
