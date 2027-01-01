# Private transfer recipient for #251 / #260 review packages

Dedicated age v1 recipient generated in the Claude Code signing session on 2027-01-01 for the
encrypted review package handoff (revision 3 and later). The private identity exists only inside
that session's container and is never exported, committed or posted. Authentication: this file
arrives in a commit signed by the same SSH key that signed 9bd68df and 1dbe8228.

```
age1e8s6gypqw6c2pfc60fc6h3vwt2cysq2yw605aq6sq96xehp2u32q60795z
```

Usage: `age -r age1e8s6gypqw6c2pfc60fc6h3vwt2cysq2yw605aq6sq96xehp2u32q60795z -o package.zip.age package.zip`, then commit the ciphertext as a Git blob
(base64 text is fine) or attach it privately, and post only the blob id and the ciphertext SHA-256.

If the session container is reclaimed before the package is decrypted, this identity is lost and a
new recipient will be published the same way. Older packages must then be re-encrypted.
