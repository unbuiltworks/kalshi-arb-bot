# Private return of the signed successor 038804db (ciphertext only)

`return_038804db.tar.age.b64` is base64 text of an `age` ciphertext encrypted ONLY to the owner's review
recipient `age1g2mrcmzh75y8kv6usv88sd6t9uw4z9z776w6spqspapfazm8n43qdc8739` (#251 comment 8289042047).
Nobody else, this session included, can decrypt it. Decode the base64, then `age -d`.

| item | SHA-256 |
|---|---|
| ciphertext (after base64 decoding) | 7f591ed71584de37b6cb2f21bcc503439ee90374496f2917808abfa2f3d0bc30 |
| plaintext tar | c4c2460190379ca2fbcda903d73dd9e800845309d9f59a93e889c3c6ccc7880b |
| git bundle inside (`l5-btc5m-mo-money-successor.bundle`, `1dbe8228..038804db`) | 6b796acb8ac505c878cadd9270fd8ee461af9b4cb8905368271497b9e8aa43f6 |

Inside: the bundle of the three signed commits `e402b494` -> `cde7fc8f` -> `038804dbb99db10a87de5ab1ed579636835846fc`
(parent `1dbe822856da7f92b49d0ac456d97b9a36beedb3`), the successor report, the (expired, never approved or
armed) rehearsal package and its bound admission package, the admission run report, supplement check outputs,
regression logs and failure-id lists, signature verification output, and a `SHA256SUMS` over all of them.
No credentials, identities, account data or order documents. Engineering only; nothing deployed, armed or sent.
