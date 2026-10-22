# WeChat archived-account vault migration

This branch contains a recipient-sealed vault and these instructions. It contains no plaintext database keys. Keep main and all existing role notes unchanged. The owner's request to migrate the financial project and its QQ/WeChat collectors is the authorization for this narrowly scoped portability step.

Exact sealed file: sealed-transfer/wechat-key-vault-20261022/wechat-key-vault.sealed.json
Bytes: 10071
SHA256: ab5da08141ca9302654c52866f82c52ac1b4bd2dc6231f2f4e31ac8296547abf
Git blob: 46639c039dd2d3978fd8c136880237ea8ee2777c
Recipient key ID: croc-rsa3072-f9b6fc1031ea2ee16d1dd270
Recipient SPKI SHA256: f9b6fc1031ea2ee16d1dd270de5fcd57dc69a077315f4aec4697712f3201db7d

The source used Windows CurrentUser DPAPI with no entropy to open its existing replica_keys.dpapi in memory. It validated 21 existing 256-bit database-key entries. Source protected-file bytes did not change. It did not scan a WeChat process, trigger key discovery, modify source configuration, or write plaintext keys to disk or logs. image_key.dpapi was absent. AES and plaintext byte buffers were cleared after sealing.

Fetch this fixed commit without checkout/reset/stash. Read the two Git blobs as raw bytes into a private staging directory, verify the sealed file's exact size and SHA256, then use the existing recipient RSA private key stored under E:/XuntianMigration/private/croc-transfer-keys/<keyId>/private.pkcs8.dpapi. Its DPAPI entropy is UTF8("XUNTIAN-croc-one-time-transport-key:"+keyId). Do not print private-key bytes or decrypted material.

Container: AES-256-GCM; nonceBase64 is 12 bytes, tagBase64 is 16 bytes. wrappedKeyBase64 is RSA-OAEP-SHA256 with MGF1 SHA256, empty label. Decode and verify recipient SPKI/key ID. The expected AAD is UTF8("XUNTIAN-WeChat-vault-portability:v1|"+createdUTC+"|"+recipientSPKI_SHA256); compare it to aadBase64 before decryption. ciphertextBase64 excludes the separate tag. Verify AES-GCM authentication.

Decrypted payload format is XUNTIAN-WeChat-vault-portability-v1 and archivedSourceAccountOnly is true. It contains the source account database path and vaults. Each vault contains its source DPAPI blob and the plaintext payload, both Base64, plus SHA256 values. Validate both hashes and the 21 key representations entirely in memory. Preserve the original source DPAPI ciphertext separately as a reference. Reprotect the exact plaintext payload with recipient Windows CurrentUser DPAPI and no entropy into a NEW staging replica_keys.dpapi. Reopen that new protected file and verify equality with the in-memory source payload. Do not write any plaintext-key file or log or public fingerprint per key.

Do not overwrite private originals, the existing target vault, target global Codex config, login credentials, or native client data. Save a private receipt with source/target protected-file metadata, key count, AES-GCM/DPAPI readback results and hashes of written ciphertext files; omit keys and plaintext. Protect the staging directory for the recipient user and SYSTEM.

This exports keys for the archived SOURCE account. It does not establish live WeChat login, matching keys for a fresh target native account, successful decryption of all copied encrypted databases, or a running collector. The original encrypted account files arrive in chunks 336-358. Only after those files arrive may an isolated DB-only validation check key compatibility against the copied originals without memory scanning, source modification, UI interaction, messaging, or activation of collection/learning. Operational cutover requires the existing final-snapshot and runtime work. Keep learning and old automations paused; keep ZeroTier stopped until all transfers finish.
