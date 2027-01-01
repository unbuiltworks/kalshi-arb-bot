# Private return of the signed combined build e402b494 (ciphertext only)

`return_e402b494.tar.age.b64` is base64 text of an `age` ciphertext encrypted ONLY to the owner's review
recipient `age1g2mrcmzh75y8kv6usv88sd6t9uw4z9z776w6spqspapfazm8n43qdc8739` (#251 comment 8289042047).
Nobody else, this session included, can decrypt it. Decode the base64, then `age -d`.

| item | SHA-256 |
|---|---|
| ciphertext (after base64 decoding) | e16dd265204efa2be1966684a8333b7c36b6a58380267663a101990018786f61 |
| plaintext tar | dd0910107c40fec95a8b2f97809b5c11f33101e24a30a5fc1b380e2ceeb61b59 |
| git bundle inside (`l5-btc5m-mo-money-combined-e402b494.bundle`, 103,599 bytes) | 22e4555ef029e33c6265d1c851794ac55b0a0abbbefce2ef521246a4756455ca |

The tar holds the bundle of the single signed commit `e402b494718d58abef0e2669ef27c6d1d2e250a0` (parent
`1dbe822856da7f92b49d0ac456d97b9a36beedb3`), the offline report, the admission reports, the three-window
package (not approved, not armed), regression summaries and failure id lists, the revision 3 protocol log on
the combined checkout, and a `SHA256SUMS` over all of them. No credentials, identities, account data or order
documents. Engineering only; nothing deployed, armed or sent.
