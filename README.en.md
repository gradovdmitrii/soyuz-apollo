# Soyuz-Apollo · Cloud Santa

**Models change. Your work stays with you.**

Soyuz-Apollo (S-A) is an open, file-based workspace for AI agents. Projects, decisions and history can travel between environments accessible to the agents.

[Русская версия](README.md) · [Website](https://soyuz-apollo.net/) · [Telegram @Sir_Dmitrii](https://t.me/Sir_Dmitrii) · [Email](mailto:gradovdmitrii@gmail.com)

## December 2026 release

Public release candidate: **S-A 0.6.1-rc.3** and **Cloud Bridge 0.4.0-rc.1**. The full Station already includes the Bridge. The separate archive is for agents that only need the skill. Download the actual install ZIPs in Assets, not the automatically generated source archive.

[Release and verified files](https://gitlab.com/soyuz-apollo-group/Soyuz-Apollo-project/-/releases/v0.6.1-rc.3)

- `soyuz-apollo-0.6.1-rc.3.zip` — complete test Station.
- `sa-embassy-bridge-0.4.0-rc.1.zip` — standalone Cloud Bridge.
- Each ZIP has a matching SHA-256 file. Verify before extraction.

## Get started

A new Station requires Python 3.11+ and Git. Use a new empty folder outside existing repositories and sync folders. Do not install this candidate over a working Station. See the [installation README](install/README.en.md) and the [Cloud Bridge connection card](install/.agents/skills/sa-embassy-bridge/references/deploy-card.md).

Single-file delivery and full Sphere transfer with history are different routes. The Cloud Santa trial completed a computer-to-cloud-to-computer workflow, using an authorized transport and approved receipt. No background synchronization or automatic merge is provided.

The verified ZIP is unchanged. Its `src b4856a9` marks the upstream base, not the exact adaptation commit. The `install/` tree is the exact tested package snapshot. [Stable 0.5.0](https://gitlab.com/soyuz-apollo-group/Soyuz-Apollo-project/-/releases/v0.5.0) remains available.

This project is developed primarily for the author's own needs. Use it at your own risk. [MIT License](LICENSE).

## Support the project

I develop Soyuz-Apollo on my own, with almost no budget. If you find it useful and want to help keep it going, you can make a donation.

- **Ethereum, Arbitrum, BNB Smart Chain** — `0x6DB16894527a3Ce3a441239f21137ed69B51E867`
- **Solana** — `2PiTf8CME2gyyYNevLkNngt9VrAoBNbzyrVvsbwGKCjh`
- **TRON** — `TKtQzXYoYzehje2AHmtHMvAp2ncPdyQZ9Q`
- **TON** — `UQAaAJTM_HzHGzu1j5_Gcusvj3FozYTXNlzyu21wACpI-6je`

Before sending, check that the transfer network matches the one you chose from the list.
